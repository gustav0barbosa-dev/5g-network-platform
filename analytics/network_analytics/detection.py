"""Pontuacoes e alertas explicados, sem gabarito."""

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet

from network_analytics.artifact import Artifact
from network_analytics.dataset import INDICATORS, MINUTE, OUTAGE, Metrics, in_range, isoformat, load_metrics
from network_analytics.evaluation import build_alerts
from network_analytics.features import FeatureSet, SeasonalReference, build_features, fit_reference

EXPLANATION_SIZE = 3


def network_reference(metrics: Metrics, artifact: Artifact, new_network: bool) -> SeasonalReference:
    """Em rede nova, a referencia vem do inicio dos proprios dados, sem rotulos. O resto nao muda."""
    if not new_network:
        return artifact.reference
    limits = artifact.shares.range(metrics.manifest, "train")
    return fit_reference(metrics.select(in_range(metrics.time, limits)))


def detect(artifact: Artifact, folder: Path, output: Path, *, new_network: bool = False) -> list[dict]:
    """Grava scores.parquet e alerts.json e devolve os alertas.

    Em rede nova so pontua depois do periodo de referencia: antes dele a referencia conteria o futuro.
    """
    metrics = load_metrics(folder)
    manifest, detector = metrics.manifest, artifact.selected
    data = build_features(metrics, network_reference(metrics, artifact, new_network))
    scores = detector.score(data)
    if new_network:
        limits = artifact.shares.range(manifest, "after_train")
        rows = in_range(data.metrics.time, limits)
        data = FeatureSet(data.metrics.select(rows), data.smooth[rows], data.expected[rows])
        scores = scores[rows]
        metrics = metrics.select(in_range(metrics.time, limits))
    detected = detector.detect(scores)

    interval = manifest.interval_minutes * MINUTE
    alerts = [
        {
            "cell_code": manifest.cells[alert.cell],
            "rule": detector.name,
            "started_at": isoformat(alert.start),
            "ended_at": isoformat(alert.end),
            "max_score": float(scores[alert.rows].max()),
            "explanation": explain(data, alert.rows),
        }
        for alert in build_alerts(data.metrics.cell, data.metrics.time, detected, interval)
    ]
    alerts += [
        {
            "cell_code": manifest.cells[alert.cell],
            "rule": OUTAGE,
            "started_at": isoformat(alert.start),
            "ended_at": isoformat(alert.end),
            "max_score": None,
            "explanation": [],
        }
        for alert in build_alerts(metrics.cell, metrics.time, metrics.is_outage, interval)
    ]
    alerts.sort(key=lambda alert: (alert["cell_code"], alert["started_at"]))

    output.mkdir(parents=True, exist_ok=True)
    pa.parquet.write_table(_score_table(metrics, scores, detected), output / "scores.parquet")
    text = json.dumps(alerts, ensure_ascii=False, indent=2)
    (output / "alerts.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    return alerts


def explain(data: FeatureSet, rows: np.ndarray) -> list[dict]:
    """Indicadores com maior desvio sazonal medio nas medicoes detectadas do alerta."""
    ranking = []
    for indicator, name in enumerate(INDICATORS):
        observed, deviation = data.metrics.values[rows, indicator], data.smooth[rows, indicator]
        # So as medicoes em que o indicador existe, para comparar observado e esperado nas mesmas linhas.
        known = rows[~np.isnan(observed) & ~np.isnan(deviation)]
        if known.size:
            ranking.append(
                {
                    "indicator": name,
                    "deviation": round(float(data.smooth[known, indicator].mean()), 2),
                    "observed": round(float(data.metrics.values[known, indicator].mean()), 3),
                    "expected": round(float(data.expected[known, indicator].mean()), 3),
                }
            )
    return sorted(ranking, key=lambda item: -abs(item["deviation"]))[:EXPLANATION_SIZE]


def _score_table(metrics: Metrics, scores: np.ndarray, detected: np.ndarray) -> pa.Table:
    """Uma linha por medicao. Em outage nao ha pontuacao."""
    available = ~metrics.is_outage
    all_scores, all_detected = np.full(len(metrics), np.nan), np.zeros(len(metrics), dtype=bool)
    all_scores[available], all_detected[available] = scores, detected
    return pa.table(
        {
            "cell_code": pa.array(metrics.manifest.cells).take(pa.array(metrics.cell)),
            "timestamp": pa.array(metrics.time).cast(pa.timestamp("us", tz="UTC")),
            "score": pa.array(all_scores, from_pandas=True),
            "detected": all_detected,
            "outage": ~available,
        }
    )
