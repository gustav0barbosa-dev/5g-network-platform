"""Avaliacao continua (7.2) e drift (7.3) das analises concluidas, pela API. Uso: network_analytics monitor.

Para cada analise concluida, uma vez:
1. busca as medicoes da simulacao no periodo analisado; o periodo avaliado vai da primeira a ultima medicao
   que chegou, porque uma transmissao pode cobrir so parte da simulacao;
2. compara os alertas do detector com o gabarito, por alerta e por evento, com as definicoes da Etapa 3
   (`event_metrics`). O periodo de treino e validacao da simulacao do treino e "seen"; o resto, "unseen";
3. compara a distribuicao das medicoes e das features com a do treino do modelo (drift-reference.json).

O gabarito so e lido aqui, depois da analise concluida: o detector nunca o ve.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
import numpy as np

from network_analytics.catalog import Artifacts
from network_analytics.dataset import (
    DAY,
    INDICATORS,
    MINUTE,
    OUTAGE,
    Event,
    Manifest,
    Metrics,
    _parse_instant,
    isoformat,
)
from network_analytics.drift import compare, load_reference, variables
from network_analytics.errors import AnalyticsError
from network_analytics.evaluation import Alert, event_metrics
from network_analytics.live import manifest_from
from network_analytics.publisher import get_json, pages, put_json

logger = logging.getLogger("network_analytics.monitor")
METRICS_PAGE = 1000


@dataclass
class Monitor:
    client: httpx.Client
    artifacts: Artifacts
    heartbeat: Callable[[dict], None] = lambda _: None
    done: set[str] = field(default_factory=set)
    _warned: set[tuple[str, str]] = field(default_factory=set)

    def run(self, interval: float, stopping: threading.Event, *, once: bool = False) -> None:
        while True:
            try:
                self.round()
            except AnalyticsError as exc:
                logger.warning("Rodada interrompida, nova tentativa em %.0f s: %s", interval, exc)
            self.heartbeat({"analyses_done": len(self.done)})
            if once or stopping.wait(interval):
                return

    def round(self) -> int:
        """Processa as analises concluidas ainda pendentes. Devolve quantas terminaram nesta rodada."""
        finished = 0
        for analysis in pages(self.client, "/analyses"):
            if analysis["status"] != "completed" or analysis["id"] in self.done:
                continue
            try:
                if self.process(analysis):
                    self.done.add(analysis["id"])
                    finished += 1
            except AnalyticsError as exc:
                self._warn(analysis["id"], "falha", f"Análise {analysis['id']}: {exc}")
            self.heartbeat({"analyses_done": len(self.done)})  # uma rodada longa nao parece parada
        return finished

    def process(self, analysis: dict) -> bool:
        """True quando a avaliacao e o drift da analise estao gravados."""
        analysis_id = analysis["id"]
        evaluated = bool(get_json(self.client, "/model-evaluations", analysis_run_id=analysis_id, limit=1))
        drifted = bool(get_json(self.client, "/drift-reports", analysis_run_id=analysis_id, limit=1))
        if evaluated and drifted:
            return True
        model = get_json(self.client, f"/model-versions/{analysis['model_version']['id']}")
        if model["registered_at"] is None:
            # Sem o registro nao se sabe o que o modelo viu no treino, e "seen" e "unseen" nao teriam sentido.
            self._warn(
                analysis_id, "registro", f"Análise {analysis_id}: versão {model['version']} sem registro"
            )
            return False
        manifest = manifest_from(get_json(self.client, f"/simulations/{analysis['simulation_run_id']}"))
        limits = (_parse_instant(analysis["started_at"]), _parse_instant(analysis["ended_at"]))
        metrics = fetch_metrics(self.client, manifest, limits)
        if not len(metrics):
            logger.info("Análise %s sem medições no período: nada a avaliar", analysis_id)
            return True
        period = (int(metrics.time.min()), int(metrics.time.max()) + manifest.interval_minutes * MINUTE)
        if not evaluated:
            evaluations = self.evaluate(analysis, model, manifest, period)
            put_json(
                self.client,
                "/model-evaluations",
                {"analysis_run_id": analysis_id, "evaluations": evaluations},
            )
            logger.info("Análise %s avaliada: %s", analysis_id, _describe(evaluations))
        if not drifted:
            reports = self.drift(model, metrics, period, analysis_id)
            if reports is None:
                return False
            put_json(self.client, "/drift-reports", {"analysis_run_id": analysis_id, "reports": reports})
            flagged = sorted({f"{r['kind']}:{r['variable']}" for r in reports if r["alert"]})
            if flagged:
                logger.info(
                    "Análise %s: drift em %d variáveis: %s", analysis_id, len(flagged), ", ".join(flagged)
                )
            else:
                logger.info("Análise %s: sem drift", analysis_id)
        return True

    def evaluate(
        self, analysis: dict, model: dict, manifest: Manifest, period: tuple[int, int]
    ) -> list[dict]:
        anomalies = pages(self.client, "/anomalies", analysis_run_id=analysis["id"])
        events = pages(self.client, f"/simulations/{analysis['simulation_run_id']}/events")
        return [
            {"scope": scope, **evaluation_counts(manifest, anomalies, events, limits)}
            for scope, limits in split_scopes(period, model, analysis["simulation_run_id"])
        ]

    def drift(
        self, model: dict, metrics: Metrics, period: tuple[int, int], analysis_id: str
    ) -> list[dict] | None:
        sha256 = model["artifact_sha256"]
        folder = self.artifacts.folder(sha256)
        if folder is None:
            self._warn(
                analysis_id,
                "artefato",
                f"Drift da análise {analysis_id} adiado: artefato {sha256[:12]} fora das pastas",
            )
            return None
        profile = load_reference(folder)
        reference = self.artifacts(sha256).detector.reference
        known = set(reference.cells)
        with_features = all(code in known for code in metrics.manifest.cells)
        current = variables(metrics, reference if with_features else None, period)
        start, end = profile["period"]
        return [
            item
            | {
                "reference_start": start,
                "reference_end": end,
                "current_start": isoformat(period[0]),
                "current_end": isoformat(period[1]),
            }
            for item in compare(profile, current)
        ]

    def _warn(self, analysis_id: str, reason: str, message: str) -> None:
        """Uma vez por analise e motivo: a rodada seguinte tenta de novo, sem repetir o aviso."""
        if (analysis_id, reason) not in self._warned:
            self._warned.add((analysis_id, reason))
            logger.warning(message)


def split_scopes(
    period: tuple[int, int], model: dict, simulation_id: str
) -> list[tuple[str, tuple[int, int]]]:
    """Ate o fim da validacao, a simulacao do treino foi vista pelo modelo; depois dele, nao."""
    start, end = period
    if model["training_simulation_run_id"] != simulation_id:
        return [("unseen", period)]
    seen_end = _parse_instant(model["validation"]["periods"]["validation"][1])
    if seen_end <= start:
        return [("unseen", period)]
    if seen_end >= end:
        return [("seen", period)]
    return [("seen", (start, seen_end)), ("unseen", (seen_end, end))]


def evaluation_counts(
    manifest: Manifest, anomalies: list[dict], events: list[dict], limits: tuple[int, int]
) -> dict:
    """Contagens por alerta e por evento. Os alertas da regra de outage ficam de fora, como na Etapa 3."""
    position = {code: index for index, code in enumerate(manifest.cells)}
    alerts = []
    for item in anomalies:
        start = _parse_instant(item["started_at"])
        if item["rule"] != OUTAGE and item["cell_code"] in position and limits[0] <= start < limits[1]:
            alerts.append(
                Alert(
                    position[item["cell_code"]],
                    start,
                    _parse_instant(item["confirmed_at"]),
                    _parse_instant(item["ended_at"]),
                    np.empty(0, dtype=int),
                )
            )
    known = [
        Event(
            position[e["cell_code"]],
            e["event_type"],
            e["severity"],
            _parse_instant(e["started_at"]),
            _parse_instant(e["ended_at"]),
        )
        for e in events
        if e["cell_code"] in position
    ]
    result = event_metrics(alerts, known, limits, len(manifest.cells))
    cells = len(manifest.cells)
    return {
        "period_start": isoformat(limits[0]),
        "period_end": isoformat(limits[1]),
        "cells": cells,
        "cell_days": cells * (limits[1] - limits[0]) / DAY,
        **{name: result[name] for name in ("events", "events_detected", "alerts", "false_alerts")},
        "outage_only_alerts": result["outage_only_alerts"],
        "median_delay_minutes": result["median_delay_minutes"],
    }


def fetch_metrics(client: httpx.Client, manifest: Manifest, limits: tuple[int, int]) -> Metrics:
    """As medicoes da simulacao no periodo, celula por celula, no formato do analytics."""
    cell, time, values, availability = [], [], [], []
    for position, code in enumerate(manifest.cells):
        found = get_json(client, f"/cells/by-code/{code}", missing_ok=True)
        if found is None:
            continue  # celula que nunca recebeu medicao
        cell_id = found["id"]
        rows = pages(
            client,
            "/metrics",
            size=METRICS_PAGE,
            cell_id=cell_id,
            simulation_run_id=manifest.simulation_run_id,
            start=isoformat(limits[0]),
            end=isoformat(limits[1]),
        )
        for row in rows:
            cell.append(position)
            time.append(_parse_instant(row["timestamp"]))
            values.append([np.nan if row[name] is None else float(row[name]) for name in INDICATORS])
            availability.append(float(row["availability"]))
    order = np.lexsort((np.array(time, dtype=np.int64), np.array(cell, dtype=np.int64)))
    return Metrics(
        manifest,
        np.array(cell, dtype=np.int64)[order],
        np.array(time, dtype=np.int64)[order],
        np.array(values, dtype=float).reshape(-1, len(INDICATORS))[order],
        np.array(availability, dtype=float)[order],
    )


def _describe(evaluations: list[dict]) -> str:
    return "; ".join(
        f"{item['scope']}: {item['events_detected']}/{item['events']} eventos, "
        f"{item['false_alerts']} de {item['alerts']} alertas falsos"
        for item in evaluations
    )
