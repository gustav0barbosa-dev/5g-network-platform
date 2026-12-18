"""Metricas por medicao, por evento e por alerta, com intervalos por reamostragem de celulas."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from sklearn.metrics import average_precision_score

from network_analytics.dataset import DAY, MINUTE, OUTAGE, Event, Metrics, in_range, label_rows
from network_analytics.detectors import SEED, Detector
from network_analytics.features import FeatureSet

ALERT_GAP = 15 * MINUTE
ALERT_MINIMUM = 2
RESAMPLES = 2000
SEVERITY_LIMITS = (0.25, 0.4, 0.55, 0.7, 1.0)
DURATION_LIMITS = (60, 120, 180, 240)


@dataclass(frozen=True)
class Alert:
    """Sequencia de medicoes detectadas na mesma celula, em [start, end)."""

    cell: int
    start: int
    confirmed: int  # instante da segunda medicao detectada
    end: int
    rows: np.ndarray  # linhas detectadas


def build_alerts(cell: np.ndarray, time: np.ndarray, detected: np.ndarray, interval: int) -> list[Alert]:
    """Une deteccoes separadas por ate 15 minutos e descarta sequencias com menos de 2.

    Recebe linhas ordenadas por celula e instante. `interval` e a duracao de uma medicao.
    """
    rows = np.flatnonzero(detected)
    if not rows.size:
        return []
    breaks = (np.diff(cell[rows]) != 0) | (np.diff(time[rows]) > ALERT_GAP)
    return [
        Alert(int(cell[g[0]]), int(time[g[0]]), int(time[g[1]]), int(time[g[-1]]) + interval, g)
        for g in np.split(rows, np.flatnonzero(breaks) + 1)
        if g.size >= ALERT_MINIMUM
    ]


def crosses(alert: Alert, event: Event) -> bool:
    return alert.cell == event.cell and alert.start < event.end and event.start < alert.end


def point_metrics(scores: np.ndarray, detected: np.ndarray, positive: np.ndarray) -> dict:
    """None onde a metrica nao esta definida: sem eventos nao ha recall, sem deteccoes nao ha precision."""
    hits = int((detected & positive).sum())
    found, total = int(detected.sum()), int(positive.sum())
    average = None
    if total:
        known = ~np.isnan(scores)
        lowest = scores[known].min() - 1 if known.any() else 0.0
        average = float(average_precision_score(positive, np.where(known, scores, lowest)))
    return {
        "precision": _ratio(hits, found),
        "recall": _ratio(hits, total),
        "f1": _ratio(2 * hits, found + total),
        "average_precision": average,
    }


def event_metrics(alerts: list[Alert], events: list[Event], limits: tuple[int, int], cells: int) -> dict:
    """`events` tem todos os eventos conhecidos, inclusive outage. Contam os que comecam em `limits`."""
    counted = [event for event in events if event.event_type != OUTAGE and in_range(event.start, limits)]
    delays = [delay for event in counted if (delay := detection_delay(alerts, event)) is not None]
    false_alerts = outage_alerts = 0
    for alert in alerts:
        kinds = {event.event_type for event in events if crosses(alert, event)}
        false_alerts += not kinds
        outage_alerts += kinds == {OUTAGE}
    days = (limits[1] - limits[0]) / DAY
    return {
        "events": len(counted),
        "events_detected": len(delays),
        "event_recall": _ratio(len(delays), len(counted)),
        "median_delay_minutes": float(np.median(delays)) if delays else None,
        "alerts": len(alerts),
        "false_alerts": false_alerts,
        "outage_only_alerts": outage_alerts,
        "false_alerts_per_cell_day": false_alerts / (cells * days),
    }


def detection_delay(alerts: list[Alert], event: Event) -> float | None:
    """Minutos ate a segunda medicao detectada do primeiro alerta que cruza o evento; None se nenhum cruza.

    Alerta que ja estava confirmado quando o evento comecou tem atraso zero.
    """
    confirmed = [alert.confirmed for alert in alerts if crosses(alert, event)]
    return max(0, min(confirmed) - event.start) / MINUTE if confirmed else None


def severity_band(event: Event) -> str:
    return _band(event.severity, SEVERITY_LIMITS, "{:.2f}")


def duration_band(event: Event) -> str:
    return _band(event.minutes, DURATION_LIMITS, "{:.0f}") + " min"


def _band(value: float, limits: Sequence[float], style: str) -> str:
    for lower, upper in zip((None, *limits), limits, strict=False):
        if value <= upper:
            return (
                f"até {style.format(upper)}"
                if lower is None
                else (f"{style.format(lower)} a {style.format(upper)}")
            )
    return f"mais de {style.format(limits[-1])}"


CUTS: dict[str, Callable[[Event], str]] = {
    "type": lambda event: event.event_type,
    "severity": severity_band,
    "duration": duration_band,
    "type_and_severity": lambda event: f"{event.event_type}, {severity_band(event)}",
}


def breakdown(
    key: Callable[[Event], str],
    events: list[Event],
    labels: np.ndarray,
    detected: np.ndarray,
    alerts: list[Alert],
    limits: tuple[int, int],
) -> dict[str, dict]:
    """Recall por grupo de eventos. Nao ha precision por grupo: um alerta falso nao tem tipo."""
    groups: dict[str, dict] = {}
    for position, event in enumerate(events):
        rows = labels == position
        started = in_range(event.start, limits)
        if event.event_type == OUTAGE or not (rows.any() or started):
            continue
        group = groups.setdefault(key(event), {"events": 0, "events_detected": 0, "rows": 0, "hits": 0})
        group["rows"] += int(rows.sum())
        group["hits"] += int(detected[rows].sum())
        if started:
            group["events"] += 1
            group["events_detected"] += any(crosses(alert, event) for alert in alerts)
    return {
        name: group
        | {
            "event_recall": _ratio(group["events_detected"], group["events"]),
            "row_recall": _ratio(group["hits"], group["rows"]),
        }
        for name, group in sorted(groups.items(), key=lambda item: _band_order(item[0]))
    }


def _band_order(name: str) -> tuple:
    """Ordem crescente das faixas: "até" antes dos intervalos, "mais de" no fim."""
    prefix, _, band = name.rpartition(", ")
    rank = 0 if band.startswith("até") else 2 if band.startswith("mais de") else 1
    return prefix, rank, _number(band), band


def _number(band: str) -> float:
    first = band.split(" ")[0]
    return float(first) if first.replace(".", "").isdigit() else 0.0


def bootstrap(
    cell: np.ndarray, detected: dict[str, np.ndarray], positive: np.ndarray, pairs: list[tuple[str, str]]
) -> tuple[dict[str, list[float]], dict[str, dict]]:
    """Intervalos de 95% do F1 e das diferencas de F1. Todos os detectores usam as mesmas reamostras."""
    codes, position = np.unique(cell, return_inverse=True)
    rng = np.random.default_rng(SEED)
    # Quantas vezes cada celula aparece em cada reamostra.
    weights = rng.multinomial(codes.size, np.full(codes.size, 1 / codes.size), size=RESAMPLES)

    def per_cell(rows: np.ndarray) -> np.ndarray:
        return np.bincount(position, weights=rows, minlength=codes.size)

    def f1(hits: np.ndarray, total: np.ndarray) -> np.ndarray:
        return np.divide(2 * hits, total, out=np.zeros(np.shape(total)), where=np.asarray(total) > 0)

    estimates, samples = {}, {}
    for name, found in detected.items():
        hits, total = per_cell(found & positive), per_cell(found) + per_cell(positive)
        estimates[name] = float(f1(hits.sum(), total.sum()))
        samples[name] = f1(weights @ hits, weights @ total)

    def interval(values: np.ndarray) -> list[float]:
        return [float(value) for value in np.percentile(values, [2.5, 97.5])]

    differences = {
        f"{name} - {base}": {
            "difference": estimates[name] - estimates[base],
            "interval": interval(samples[name] - samples[base]),
        }
        for name, base in pairs
    }
    return {name: interval(values) for name, values in samples.items()}, differences


def evaluate(
    metrics: Metrics,
    data: FeatureSet,
    events: list[Event],
    detectors: dict[str, Detector],
    limits: tuple[int, int],
) -> dict:
    """Avalia todos os detectores nas medicoes de `limits`. `metrics` inclui as medicoes em outage."""
    rows, labels = evaluation_rows(data, events, limits)
    cell, time, positive = data.metrics.cell[rows], data.metrics.time[rows], labels >= 0
    interval = metrics.manifest.interval_minutes * MINUTE
    cells = np.unique(metrics.cell[in_range(metrics.time, limits)]).size
    results, detected = {}, {}
    for name, detector in detectors.items():
        scores = detector.score(data, rows)
        detected[name] = detector.detect(scores)
        alerts = build_alerts(cell, time, detected[name], interval)
        results[name] = {
            "threshold": detector.threshold,
            **point_metrics(scores, detected[name], positive),
            **event_metrics(alerts, events, limits, cells),
            "breakdown": {
                cut: breakdown(key, events, labels, detected[name], alerts, limits)
                for cut, key in CUTS.items()
            },
        }
    pairs = [(name, "threshold") for name in detectors if name != "threshold"]
    pairs += [("isolation_forest", "seasonal_deviation"), ("lof", "seasonal_deviation")]
    intervals, differences = bootstrap(cell, detected, positive, pairs)
    for name, interval_95 in intervals.items():
        results[name]["f1_interval"] = interval_95
    return {
        "rows": int(rows.size),
        "event_rows": int(positive.sum()),
        "cells": int(cells),
        "days": (limits[1] - limits[0]) / DAY,
        "detectors": results,
        "f1_differences": differences,
        "outage": outage_metrics(metrics, events, limits),
    }


def evaluation_rows(
    data: FeatureSet, events: list[Event], limits: tuple[int, int]
) -> tuple[np.ndarray, np.ndarray]:
    """Linhas do periodo que entram nas metricas e o evento de cada uma. Outage tem avaliacao propria."""
    labels = label_rows(data.metrics, events)
    outages = [position for position, event in enumerate(events) if event.event_type == OUTAGE]
    rows = np.flatnonzero(in_range(data.metrics.time, limits) & ~np.isin(labels, outages))
    return rows, labels[rows]


def outage_metrics(metrics: Metrics, events: list[Event], limits: tuple[int, int]) -> dict:
    """Regra availability = 0, com a mesma definicao de alerta."""
    metrics = metrics.select(in_range(metrics.time, limits))
    interval = metrics.manifest.interval_minutes * MINUTE
    alerts = build_alerts(metrics.cell, metrics.time, metrics.is_outage, interval)
    outages = [event for event in events if event.event_type == OUTAGE]
    counted = [event for event in outages if in_range(event.start, limits)]
    delays = [delay for event in counted if (delay := detection_delay(alerts, event)) is not None]
    return {
        "events": len(counted),
        "events_detected": len(delays),
        "median_delay_minutes": float(np.median(delays)) if delays else None,
        "alerts": len(alerts),
        "false_alerts": sum(not any(crosses(alert, event) for event in outages) for alert in alerts),
    }


def _ratio(part: float, total: float) -> float | None:
    return part / total if total else None
