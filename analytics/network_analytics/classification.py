"""Exemplos de classificacao a partir de um dataset, treino e avaliacao das abordagens."""

from dataclasses import dataclass

import numpy as np

from network_analytics.alerts import (
    CLASSES,
    NORMAL,
    STAGES,
    AlertCase,
    Scored,
    build_cases,
    label,
    matched_event,
    score_period,
    variables,
)
from network_analytics.artifact import Artifact
from network_analytics.classifier import NORMAL_INDEX, Approach, Examples, Selection, macro_f1, per_class_f1
from network_analytics.dataset import (
    DAY,
    OUTAGE,
    Event,
    Metrics,
    Shares,
    in_range,
    load_answer_key,
    load_metrics,
)
from network_analytics.detectors import SEED
from network_analytics.evaluation import RESAMPLES, _band_order, crosses, duration_band, severity_band


@dataclass(frozen=True)
class Record:
    case: AlertCase
    x: dict[str, np.ndarray]  # variaveis por momento
    label: str | None = None  # so com gabarito
    event: Event | None = None


@dataclass(frozen=True)
class Collected:
    scored: Scored
    records: list[Record]  # todos os alertas, inclusive outage


def collect(
    artifact: Artifact,
    metrics: Metrics,
    limits: tuple[int, int],
    *,
    new_network: bool,
    events: list[Event] | None = None,
) -> Collected:
    """Alertas de `limits` com suas variaveis. Sem `events`, nenhum rotulo e lido."""
    return collect_scored(score_period(artifact, metrics, limits, new_network=new_network), events)


def collect_scored(scored: Scored, events: list[Event] | None = None) -> Collected:
    records = []
    for case in build_cases(scored):
        x = {} if case.is_outage else {stage: variables(scored, case, stage) for stage in case.moments}
        if events is None:
            records.append(Record(case, x))
        else:
            records.append(Record(case, x, label(case, events), matched_event(case, events)))
    return Collected(scored, records)


def labeled(records: list[Record], stage: str) -> list[Record]:
    """Alertas do detector com rotulo e com o momento disponivel. Alerta que so cruza outage fica de fora."""
    return [r for r in records if not r.case.is_outage and r.label is not None and stage in r.x]


def examples(records: list[Record], stage: str) -> Examples:
    chosen = labeled(records, stage)
    width = len(next(iter(chosen)).x[stage]) if chosen else 0
    x = np.array([r.x[stage] for r in chosen]).reshape(len(chosen), width)
    y = np.array([CLASSES.index(r.label) for r in chosen], dtype=int)
    return Examples(x, y, np.array([r.case.cell for r in chosen], dtype=int))


def development_examples(artifact: Artifact, folder, shares: Shares) -> dict[str, dict[str, Examples]]:
    """Treino e validacao do dataset do detector. A particao de teste nao e carregada."""
    metrics = load_metrics(folder, until_share=shares.before_test)
    events = load_answer_key(folder, metrics.manifest, until_share=shares.before_test)
    result = {}
    for split in ("train", "validation"):
        limits = shares.range(metrics.manifest, split)
        records = collect(artifact, metrics, limits, new_network=False, events=events).records
        result[split] = {stage: examples(records, stage) for stage in STAGES}
    return result


def evaluate_approaches(
    selection: Selection, collected: Collected, events: list[Event], limits: tuple[int, int]
) -> dict:
    """Todas as abordagens, nos dois momentos, com as mesmas reamostras de celulas."""
    cells = np.unique(collected.scored.metrics.cell[in_range(collected.scored.metrics.time, limits)]).size
    days = (limits[1] - limits[0]) / DAY
    result = {}
    for name, approach in selection.approaches.items():
        result[name] = {
            stage: evaluate_stage(approach, collected.records, stage, events, limits, cells, days)
            for stage in STAGES
        }
    alerts = labeled(collected.records, "confirmation")
    return {
        "alerts": len(alerts),
        "real_alerts": sum(r.label != NORMAL for r in alerts),
        "false_alerts": sum(r.label == NORMAL for r in alerts),
        "cells": int(cells),
        "days": days,
        "approaches": result,
    }


def evaluate_stage(
    approach: Approach,
    records: list[Record],
    stage: str,
    events: list[Event],
    limits: tuple[int, int],
    cells: int,
    days: float,
) -> dict:
    chosen = labeled(records, stage)
    data = examples(records, stage)
    predicted = approach.predict(data.x, stage) if len(data) else np.empty(0, dtype=int)
    real = data.y != NORMAL_INDEX
    discarded = predicted == NORMAL_INDEX
    matrix = np.zeros((len(CLASSES), len(CLASSES)), dtype=int)
    np.add.at(matrix, (data.y, predicted), 1)
    intervals = _bootstrap(data, predicted)
    return {
        "alerts": len(data),
        "macro_f1": macro_f1(data.y, predicted),
        "macro_f1_interval": intervals["macro_f1"],
        "f1": dict(zip(CLASSES, per_class_f1(data.y, predicted), strict=True)),
        "confusion": {"classes": list(CLASSES), "rows_are_labels": matrix.tolist()},
        "false_discarded": _share(discarded & ~real, ~real),
        "false_discarded_interval": intervals["false_discarded"],
        "real_kept": _share(~discarded & real, real),
        "real_kept_interval": intervals["real_kept"],
        "real_correct_type": _share((predicted == data.y) & real, real),
        "events_lost": _events_lost(records, chosen, discarded, events, limits),
        "false_alerts_per_cell_day": {
            "before": int((~real).sum()) / (cells * days),
            "after": int((~real & ~discarded).sum()) / (cells * days),
        },
        "by_severity": _cut(chosen, predicted, real, lambda event: severity_band(event)),
        "by_duration": _cut(chosen, predicted, real, lambda event: duration_band(event)),
    }


def _events_lost(
    records: list[Record],
    chosen: list[Record],
    discarded: np.ndarray,
    events: list[Event],
    limits: tuple[int, int],
) -> dict:
    """Eventos que algum alerta detectava e que deixam de ser detectados porque todos foram descartados.

    Alertas sem este momento (ainda abertos no fim dos dados) nao sao descartados.
    """
    removed = {id(record) for record, gone in zip(chosen, discarded, strict=True) if gone}
    detectors = [r for r in records if not r.case.is_outage]
    detected = lost = 0
    for event in events:
        if event.event_type == OUTAGE or not in_range(event.start, limits):
            continue
        crossing = [r for r in detectors if crosses(r.case, event)]
        if crossing:
            detected += 1
            lost += all(id(r) in removed for r in crossing)
    return {"detected_before": detected, "lost": lost}


def _cut(chosen: list[Record], predicted: np.ndarray, real: np.ndarray, key) -> dict:
    groups: dict[str, dict] = {}
    for record, guess, is_real in zip(chosen, predicted, real, strict=True):
        if not is_real or record.event is None:
            continue
        group = groups.setdefault(key(record.event), {"alerts": 0, "kept": 0, "correct_type": 0})
        group["alerts"] += 1
        group["kept"] += int(guess != NORMAL_INDEX)
        group["correct_type"] += int(CLASSES[guess] == record.label)
    return dict(sorted(groups.items(), key=lambda item: _band_order(item[0])))


def _bootstrap(data: Examples, predicted: np.ndarray) -> dict[str, list[float]]:
    """Intervalos de 95% reamostrando celulas: a matriz de confusao de cada celula entra com o seu peso."""
    names = ("macro_f1", "false_discarded", "real_kept")
    if not len(data):
        return dict.fromkeys(names, [0.0, 0.0])
    codes, position = np.unique(data.cells, return_inverse=True)
    per_cell = np.zeros((codes.size, len(CLASSES), len(CLASSES)))
    np.add.at(per_cell, (position, data.y, predicted), 1)
    weights = np.random.default_rng(SEED).multinomial(
        codes.size, np.full(codes.size, 1 / codes.size), RESAMPLES
    )
    matrices = np.einsum("rc,cij->rij", weights, per_cell)
    hits = np.diagonal(matrices, axis1=1, axis2=2)
    totals = matrices.sum(axis=2) + matrices.sum(axis=1)
    f1 = np.divide(2 * hits, totals, out=np.zeros_like(hits), where=totals > 0).mean(axis=1)
    false = matrices[:, NORMAL_INDEX, :]
    real = np.delete(matrices, NORMAL_INDEX, axis=1)
    discarded = np.divide(
        false[:, NORMAL_INDEX], false.sum(axis=1), out=np.zeros(RESAMPLES), where=false.sum(axis=1) > 0
    )
    kept = 1 - np.divide(
        real[:, :, NORMAL_INDEX].sum(axis=1),
        real.sum(axis=(1, 2)),
        out=np.ones(RESAMPLES),
        where=real.sum(axis=(1, 2)) > 0,
    )
    return {
        name: [float(value) for value in np.percentile(values, [2.5, 97.5])]
        for name, values in zip(names, (f1, discarded, kept), strict=True)
    }


def _share(part: np.ndarray, whole: np.ndarray) -> float | None:
    return float(part.sum() / whole.sum()) if whole.sum() else None
