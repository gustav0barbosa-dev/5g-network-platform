"""Os testes de vazamento: o que train grava nao pode depender do teste, e o modelo nao pode ver rotulos."""

import json

import numpy as np
import pytest

from network_analytics import training
from network_analytics.dataset import Shares, in_range, load_answer_key, load_metrics
from network_analytics.evaluation import evaluate
from network_analytics.features import build_features

FOREST = ({"n_estimators": 10, "max_samples": 256, "max_features": 1.0},)
LOF = ({"n_neighbors": 20},)


def train(folder):
    return training.train(folder, forest_grid=FOREST, lof_grid=LOF)


def everything(result, folder):
    """Pontuacoes de todos os detectores em todo o dataset."""
    data = build_features(load_metrics(folder), result.reference)
    # threshold pontua com o indicador escolhido na validacao, isto e, com rotulos.
    return {name: item.score(data) for name, item in result.detectors.items() if name != "threshold"}


def assert_same_model(first, second):
    np.testing.assert_array_equal(first.reference.median, second.reference.median)
    np.testing.assert_array_equal(first.reference.scale, second.reference.scale)


def assert_same_scores(first, second):
    assert first.keys() == second.keys()
    for name, scores in first.items():
        np.testing.assert_array_equal(scores, second[name], err_msg=name)


def choices(result):
    return {name: (item.threshold, item.parameters) for name, item in result.detectors.items()}


def test_changing_validation_and_test_values_does_not_change_the_model(builder, tmp_path):
    original = builder.save(tmp_path / "a")
    first = train(original)
    for code in builder.codes:
        builder.values[code][int(builder.steps * 0.6) :] *= 1.7
    second = train(builder.save(tmp_path / "b"))
    assert_same_model(first, second)
    assert_same_scores(everything(first, original), everything(second, original))


def test_changing_test_values_changes_nothing(builder, tmp_path):
    first = train(builder.save(tmp_path / "a"))
    for code in builder.codes:
        builder.values[code][int(builder.steps * 0.8) :] = 1e6
    second = train(builder.save(tmp_path / "b"))
    assert_same_model(first, second)
    assert choices(first) == choices(second)
    assert (first.selected, first.trials, first.validation) == (
        second.selected,
        second.trials,
        second.validation,
    )


def test_answer_key_only_changes_threshold_and_choice(builder, tmp_path):
    folder = builder.save(tmp_path)
    first = train(folder)
    # Outro gabarito: um unico evento, em outro lugar da validacao.
    path = folder / "events.json"
    events = json.loads(path.read_text(encoding="utf-8"))
    moved = events[0] | {
        "started_at": builder.times[int(builder.steps * 0.75)].isoformat(),
        "ended_at": builder.times[int(builder.steps * 0.75) + 6].isoformat(),
    }
    path.write_text(json.dumps([moved]), encoding="utf-8")
    second = train(folder)
    assert_same_model(first, second)
    assert_same_scores(everything(first, folder), everything(second, folder))
    assert choices(first) != choices(second)


def test_features_and_scores_do_not_need_the_answer_key(builder, tmp_path):
    folder = builder.save(tmp_path)
    result = train(folder)
    before = everything(result, folder)
    (folder / "events.json").unlink()
    assert_same_scores(before, everything(result, folder))


def test_two_runs_are_identical(builder, tmp_path):
    folder = builder.save(tmp_path)
    first, second = train(folder), train(folder)
    assert_same_scores(everything(first, folder), everything(second, folder))
    assert choices(first) == choices(second)
    assert first.validation == second.validation


def test_every_combination_is_recorded(builder, tmp_path):
    folder = builder.save(tmp_path)
    grid = (*FOREST, {"n_estimators": 5, "max_samples": 64, "max_features": 0.5})
    result = training.train(folder, forest_grid=grid, lof_grid=LOF)
    names = [trial["detector"] for trial in result.trials]
    assert names.count("isolation_forest") == 2
    best = max(t["validation_f1"] for t in result.trials if t["detector"] == "isolation_forest")
    assert result.validation["detectors"]["isolation_forest"]["f1"] == pytest.approx(best)


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"isolation_forest": 0.70}, "isolation_forest"),
        ({"isolation_forest": 0.609}, "seasonal_deviation"),  # diferenca menor que 0,01
        ({"isolation_forest": 0.60}, "seasonal_deviation"),
        ({"isolation_forest_raw": 0.99}, "seasonal_deviation"),  # so comparacao
        ({"threshold": 0.595}, "threshold"),
    ],
)
def test_selection_prefers_the_simplest(changes, expected):
    f1 = dict(threshold=0.5, rolling_zscore=0.4, seasonal_deviation=0.6, lof=0.1, isolation_forest=0.5)
    assert training.select(f1 | {"isolation_forest_raw": 0.4} | changes) == expected


def test_evaluation_keeps_outage_apart(builder, tmp_path):
    folder = builder.save(tmp_path)
    result = train(folder)
    metrics = load_metrics(folder)
    events = load_answer_key(folder, metrics.manifest)
    limits = Shares().range(metrics.manifest, "test")
    report = evaluate(metrics, build_features(metrics, result.reference), events, result.detectors, limits)
    outage_rows = int((in_range(metrics.time, limits) & metrics.is_outage).sum())
    assert outage_rows == 8
    assert report["rows"] == int(in_range(metrics.time, limits).sum()) - outage_rows
    assert report["event_rows"] == 24
    # Deteccao na segunda medicao em outage: 15 minutos depois do inicio.
    assert report["outage"] == {
        "events": 1,
        "events_detected": 1,
        "median_delay_minutes": 15,
        "alerts": 1,
        "false_alerts": 0,
    }
    for detector in report["detectors"].values():
        assert detector["events"] == 3
        assert set(detector["breakdown"]["type"]) == {"congestion", "interference", "backhaul_degradation"}
