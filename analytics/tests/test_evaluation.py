import numpy as np
import pytest

from network_analytics.dataset import DAY, MINUTE, Event
from network_analytics.evaluation import (
    bootstrap,
    breakdown,
    build_alerts,
    duration_band,
    event_metrics,
    point_metrics,
    severity_band,
)

FIVE = 5 * MINUTE


def alerts_from(*groups):
    """Cada grupo: (celula, passos de 5 minutos detectados)."""
    rows = [(cell, step * FIVE) for cell, steps in groups for step in steps]
    cell, time = (np.array(column) for column in zip(*rows, strict=True))
    return build_alerts(cell, time, np.ones(len(rows), dtype=bool), FIVE)


def event(start, end, kind="congestion", cell=0, severity=0.5):
    return Event(cell, kind, severity, start * FIVE, end * FIVE)


def spans(alerts):
    return [(alert.cell, alert.start // FIVE, alert.end // FIVE) for alert in alerts]


def test_gap_of_fifteen_minutes_is_merged_and_twenty_is_not():
    assert spans(alerts_from((0, [10, 13, 16]))) == [(0, 10, 17)]
    assert spans(alerts_from((0, [10, 11, 15, 16]))) == [(0, 10, 12), (0, 15, 17)]


def test_alert_needs_two_detections():
    assert spans(alerts_from((0, [10, 20, 21]))) == [(0, 20, 22)]
    assert build_alerts(np.array([0]), np.array([0]), np.array([False]), FIVE) == []


def test_different_cells_never_merge():
    assert spans(alerts_from((0, [10, 11]), (1, [12, 13]))) == [(0, 10, 12), (1, 12, 14)]
    assert alerts_from((0, [10]), (1, [11])) == []


def test_alert_crossing_two_events_detects_both():
    alerts = alerts_from((0, range(10, 20)))
    result = event_metrics(alerts, [event(8, 12), event(15, 30)], (0, DAY), cells=1)
    assert (result["events"], result["events_detected"], result["false_alerts"]) == (2, 2, 0)
    # Primeiro evento: confirmado no passo 11, 15 minutos depois do inicio. No segundo o alerta ja existia.
    assert result["median_delay_minutes"] == 7.5


def test_alert_that_only_touches_an_outage_is_neither_right_nor_false():
    events = [event(10, 20, "outage")]
    result = event_metrics(alerts_from((0, [18, 19, 20])), events, (0, DAY), cells=1)
    assert (result["false_alerts"], result["outage_only_alerts"], result["events"]) == (0, 1, 0)
    assert result["event_recall"] is None
    both = event_metrics(alerts_from((0, [18, 19, 20])), [*events, event(20, 25)], (0, DAY), cells=1)
    assert (both["events_detected"], both["outage_only_alerts"]) == (1, 0)


def test_false_alerts_per_cell_and_day():
    alerts = alerts_from((0, [10, 11, 50, 51]), (1, [10, 11]))
    result = event_metrics(alerts, [event(10, 12)], (0, 2 * DAY), cells=2)
    # O alerta da celula 1 esta no horario do evento da celula 0, mas em outra celula.
    assert result["false_alerts"] == 2
    assert result["false_alerts_per_cell_day"] == 0.5


def test_alert_touching_the_edges_of_an_event_does_not_cross_it():
    # Alerta em [10, 12): o evento que comeca em 12 e o que termina em 10 ficam fora.
    result = event_metrics(alerts_from((0, [10, 11])), [event(5, 10), event(12, 15)], (0, DAY), cells=1)
    assert (result["events_detected"], result["false_alerts"]) == (0, 1)


def test_event_counts_in_the_split_where_it_starts():
    limits = (100 * FIVE, 200 * FIVE)
    events = [event(95, 105), event(190, 220)]
    result = event_metrics(alerts_from((0, [101, 102, 195, 196])), events, limits, cells=1)
    assert (result["events"], result["events_detected"], result["false_alerts"]) == (1, 1, 0)


def test_point_metrics_by_hand():
    scores = np.array([0.9, 0.8, 0.7, 0.6, np.nan])
    positive = np.array([True, False, True, False, True])
    result = point_metrics(scores, scores >= 0.7, positive)
    assert result["precision"] == pytest.approx(2 / 3)
    assert result["recall"] == pytest.approx(2 / 3)
    assert result["f1"] == pytest.approx(2 / 3)
    # Positivos nas posicoes 1, 3 e 5 da ordem: (1/1 + 2/3 + 3/5) / 3.
    assert result["average_precision"] == pytest.approx((1 + 2 / 3 + 3 / 5) / 3)


def test_metrics_without_events_or_detections():
    scores, none = np.array([0.1, 0.2]), np.array([False, False])
    assert point_metrics(scores, none, none) == {
        "precision": None,
        "recall": None,
        "f1": None,
        "average_precision": None,
    }
    without_detections = point_metrics(scores, none, np.array([True, False]))
    assert (without_detections["precision"], without_detections["recall"]) == (None, 0)
    assert without_detections["f1"] == 0
    without_events = point_metrics(scores, np.array([True, False]), none)
    assert (without_events["precision"], without_events["recall"]) == (0, None)

    result = event_metrics([], [event(1, 5)], (0, DAY), cells=1)
    assert (result["event_recall"], result["median_delay_minutes"], result["alerts"]) == (0, None, 0)


@pytest.mark.parametrize(
    ("severity", "steps", "severity_name", "duration_name"),
    [
        (0.25, 12, "até 0.25", "até 60 min"),
        (0.26, 13, "0.25 a 0.40", "60 a 120 min"),
        (1.0, 49, "0.70 a 1.00", "mais de 240 min"),
    ],
)
def test_bands(severity, steps, severity_name, duration_name):
    item = event(0, steps, severity=severity)
    assert (severity_band(item), duration_band(item)) == (severity_name, duration_name)


def test_breakdown_counts_rows_and_events():
    events = [event(0, 4), event(10, 12, "interference"), event(20, 24, "outage")]
    labels = np.array([0, 0, 0, 0, -1, 1, 1])
    detected = np.array([True, True, False, False, True, False, False])
    alerts = alerts_from((0, [0, 1]))
    result = breakdown(lambda item: item.event_type, events, labels, detected, alerts, (0, DAY))
    assert list(result) == ["congestion", "interference"]
    reverse = breakdown(lambda item: item.event_type, events[::-1], labels, detected, [], (0, DAY))
    assert list(reverse) == ["congestion", "interference"]
    assert (result["congestion"]["row_recall"], result["congestion"]["event_recall"]) == (0.5, 1)
    assert (result["interference"]["row_recall"], result["interference"]["event_recall"]) == (0, 0)


def test_bootstrap_resamples_cells_and_is_reproducible():
    # Duas celulas com 100 medicoes: em uma tudo e detectado, na outra nada.
    cell = np.repeat([0, 1], 100)
    positive = np.ones(200, dtype=bool)
    detected = {"a": cell == 0, "b": np.zeros(200, dtype=bool)}
    intervals, differences = bootstrap(cell, detected, positive, [("a", "b")])
    # Reamostrar celulas so produz F1 0, 2/3 ou 1. Reamostrar medicoes daria um intervalo estreito.
    assert intervals["a"] == [0, 1]
    assert differences["a - b"] == {"difference": pytest.approx(2 / 3), "interval": [0, 1]}
    assert bootstrap(cell, detected, positive, [("a", "b")]) == (intervals, differences)


def test_bootstrap_uses_the_same_resamples_on_both_sides():
    rng = np.random.default_rng(0)
    cell, positive, found = np.repeat(np.arange(8), 50), rng.random(400) < 0.3, rng.random(400) < 0.3
    _, differences = bootstrap(cell, {"a": found, "b": found.copy()}, positive, [("a", "b")])
    assert differences["a - b"] == {"difference": 0, "interval": [0, 0]}
