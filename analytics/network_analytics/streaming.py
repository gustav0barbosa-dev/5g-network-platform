"""Deteccao continua de uma simulacao, sem Kafka: recebe medicoes e devolve os passos da analise.

Nao ha segunda logica: features, pontuacao, alertas, risco e explicacoes sao as funcoes da analise em lote,
chamadas sobre uma janela recente. Elas so olham para tras, entao avaliar o mesmo instante com menos historico
descartado ou com mais dados futuros da o mesmo resultado.

Marca d'agua: um instante so e avaliado quando nenhuma particao pode mais trazer, dentro da tolerancia, uma
medicao anterior a ele. Quem decide se uma medicao atrasou e a ordem da propria particao, que o Kafka
preserva; por isso reler o topico, ou reiniciar no meio, leva as mesmas decisoes.
"""

import json
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from network_analytics.alerts import STAGES, AlertCase, Scored
from network_analytics.classification import Collected, Record, collect_scored
from network_analytics.dataset import INDICATORS, MINUTE, Manifest, Metrics
from network_analytics.errors import AnalyticsError
from network_analytics.evaluation import ALERT_GAP
from network_analytics.features import SMOOTHING, Carry, FeatureSet, advance_carry, build_features
from network_analytics.operational import (
    NAMESPACE,
    Operational,
    analysis_header,
    anomaly_entry,
    assess_stage,
)
from network_analytics.risk import Assessment

# Historico guardado por celula. Precisa cobrir a janela das features e o intervalo que separa dois alertas.
HISTORY = 60 * MINUTE
assert HISTORY >= SMOOTHING + ALERT_GAP
# Olha 24 horas para tras, e nao cabe no historico. Nunca foi o escolhido, mas um artefato poderia traze-lo.
UNSUPPORTED = ("rolling_zscore",)

# Limites do contrato de metricas. O backend recusa o que estiver fora deles, e o detector precisa recusar o
# mesmo; um teste compara esta copia com docs/data-dictionary/network-metric-event.schema.json.
LIMITS = {
    "rsrp": (-156, -31),
    "sinr": (-23, 40),
    "throughput_dl": (0, 20_000),
    "throughput_ul": (0, 10_000),
    "latency_ms": (0, 10_000),
    "packet_loss": (0, 100),
    "prb_utilization": (0, 100),
    "active_connections": (0, 2_147_483_647),
    "handover_success_rate": (0, 100),
    "availability": (0, 100),
}
OPTIONAL = "handover_success_rate"  # unico que pode faltar com a celula disponivel
FIELDS = {"schema_version", "event_id", "cell_code", "timestamp", "source", "simulation_run_id", *LIMITS}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class Measurement:
    run_id: str | None
    cell_code: str
    time: int  # microssegundos desde 1970, em UTC
    values: tuple[float, ...]  # na ordem de INDICATORS; nulo e NaN
    availability: float


def parse_event(content: bytes | None) -> Measurement | None:
    """None para o que nao segue o contrato: o backend ja manda esses eventos ao DLQ, com o motivo."""
    try:
        event = json.loads(content or b"")
        if not event.keys() <= FIELDS or event.get("schema_version", "1.0") != "1.0":
            return None
        uuid.UUID(event["event_id"])
        run_id = event.get("simulation_run_id")
        run_id = str(uuid.UUID(run_id)) if run_id is not None else None
        if event["source"] not in ("simulator", "batch") or (event["source"] == "simulator" and not run_id):
            return None
        instant = datetime.fromisoformat(event["timestamp"])
        if instant.tzinfo is None:
            return None
        values = {name: _number(event.get(name), *LIMITS[name]) for name in LIMITS}
        connections = values["active_connections"]
        if not np.isnan(connections) and connections != int(connections):
            return None
        availability = values.pop("availability")
        missing = [name for name in INDICATORS if np.isnan(values[name]) and name != OPTIONAL]
        if np.isnan(availability) or (availability > 0 and missing):
            return None
        time = (instant - EPOCH) // MICROSECOND
        return Measurement(
            run_id, str(event["cell_code"]), time, tuple(values[name] for name in INDICATORS), availability
        )
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None


def _number(value: Any, lower: float, upper: float) -> float:
    if value is None:
        return np.nan
    number = float(value)
    if not lower <= number <= upper:  # tambem falso para NaN
        raise ValueError(f"fora do intervalo: {number}")
    return number


def check_supported(operational: Operational) -> None:
    if operational.detector.selected.name in UNSUPPORTED:
        raise AnalyticsError(f"O detector {operational.detector.selected.name} não funciona em streaming")


class RunDetector:
    """Estado de uma simulacao em transmissao."""

    def __init__(self, operational: Operational, manifest: Manifest, tolerance: int) -> None:
        known = set(operational.detector.reference.cells)
        if missing := [code for code in manifest.cells if code not in known]:
            raise AnalyticsError(
                f"{len(missing)} células sem referência sazonal no artefato, como {missing[0]}. "
                "Analise esta simulação em lote, com --new-network"
            )
        self.operational, self.manifest, self.tolerance = operational, manifest, tolerance
        self.interval = manifest.interval_minutes * MINUTE
        # Deterministico: reler a mesma transmissao com o mesmo artefato completa a mesma analise.
        self.analysis_id = str(
            uuid.uuid5(NAMESPACE, f"stream|{operational.sha256}|{manifest.simulation_run_id}")
        )
        limits = (manifest.start, manifest.end)
        self.header = analysis_header(operational, manifest, self.analysis_id, limits, new_network=False)
        self.counts: Counter[str] = Counter()
        self.boundary = manifest.start  # tudo antes deste instante ja foi avaliado
        self.latest: dict[int, int] = {}  # particao: maior instante recebido
        self.ended: set[int] = set()  # particoes que ja trouxeram a marca de fim
        self._cells = {code: position for position, code in enumerate(manifest.cells)}
        steps = -(-(manifest.end - manifest.start) // self.interval)
        self._seen = np.zeros((len(manifest.cells), steps), dtype=bool)
        self._pending: list[tuple[int, int, tuple[float, ...], float]] = []
        # Medicoes avaliadas e ainda guardadas, com o que ja foi calculado para cada uma (NaN em outage).
        self._kept = _metrics(manifest, [])
        self._smooth = np.empty((0, len(INDICATORS)))
        self._scores = np.empty(0)
        self._carry = Carry.empty(len(manifest.cells))
        # Avaliacoes ja emitidas dos alertas ainda guardados.
        self._emitted: dict[tuple[int, str, int], dict[str, dict]] = {}
        # (segundos, medicoes) de cada passo desde a ultima leitura. Nao vai para o estado salvo.
        self.timings: list[tuple[float, int]] = []

    def add(self, partition: int, item: Measurement) -> None:
        cell = self._cells.get(item.cell_code)
        step, rest = divmod(item.time - self.manifest.start, self.interval)
        if cell is None or rest or not 0 <= step < self._seen.shape[1]:
            self.counts["ignored"] += 1
            return
        latest = self.latest.get(partition, item.time)
        self.latest[partition] = max(latest, item.time)
        if self._seen[cell, step]:
            self.counts["duplicated"] += 1
            return
        self._seen[cell, step] = True
        if item.time < latest - self.tolerance or item.time < self.boundary:
            self.counts["late"] += 1
            return
        self.counts["accepted"] += 1
        self._pending.append((cell, item.time, item.values, item.availability))

    def end(self, partition: int) -> None:
        self.ended.add(partition)

    def finished(self, partitions: set[int]) -> bool:
        return self.ended >= partitions

    @property
    def behind(self) -> bool:
        """Alguma particao esta atras das outras, ou alguma celula ainda nao apareceu."""
        active = self._active()
        return bool(active) and (min(active) < max(active) or not self._seen.any(axis=1).all())

    def _active(self) -> list[int]:
        return [instant for partition, instant in self.latest.items() if partition not in self.ended]

    def frontier(self, *, stalled: bool = False) -> int | None:
        """Ate onde (exclusivo) ja da para avaliar.

        Vale a particao mais atrasada. Com `stalled`, quem chama ja esperou demais por uma particao ou celula
        muda, e vale a mais adiantada: uma celula sem dados nao pode parar a deteccao das outras.
        """
        active = self._active()
        if not active:
            return None
        if self.behind and stalled:
            return max(active) - self.tolerance
        if not self._seen.any(axis=1).all():
            return None
        return min(active) - self.tolerance

    def advance(self, frontier: int | None) -> list[dict]:
        """Avalia os instantes anteriores a `frontier` e devolve os passos novos, em ordem cronologica."""
        if frontier is None or frontier <= self.boundary:
            return []
        self.boundary = min(frontier, self.manifest.end)
        ready = [row for row in self._pending if row[1] < self.boundary]
        if not ready:
            return []
        self._pending = [row for row in self._pending if row[1] >= self.boundary]
        started = time.perf_counter()
        self._evaluate(_metrics(self.manifest, ready))
        collected = self._collect()
        steps = self._new_steps(collected)
        self._trim(collected)
        # Latencia de inferencia: features, pontuacao, alertas, classe, risco e explicacao das medicoes novas.
        self.timings.append((time.perf_counter() - started, len(ready)))
        return steps

    def finish(self) -> list[dict]:
        """Avalia o que falta. Um alerta ainda aberto no fim dos dados fica sem avaliacao final, como no lote;
        o ultimo passo dele informa ate onde foi."""
        steps = self.advance(self.manifest.end)
        if not len(self._kept):
            return steps
        for record in self._collect().records:
            case = record.case
            stages = self._emitted[_key(case)]
            if "final" not in stages and case.end > case.confirmed + self.interval:
                steps.append(self._entry(record, stages))
        return steps

    def _evaluate(self, new: Metrics) -> None:
        """Junta as medicoes novas as guardadas e calcula features e pontuacao so das novas."""
        old = len(self._kept)
        merged = _concatenate(self._kept, new)
        order = np.lexsort((merged.time, merged.cell))
        merged, fresh = merged.select(order), order >= old
        smooth = np.vstack([self._smooth, np.full((len(new), len(INDICATORS)), np.nan)])[order]
        scores = np.concatenate([self._scores, np.full(len(new), np.nan)])[order]

        available = np.flatnonzero(~merged.is_outage)
        data = build_features(merged, self._reference, self._carry)
        rows = np.flatnonzero(fresh[available])
        # A janela das medicoes antigas pode ja ter sido descartada: para elas vale o que foi calculado antes.
        smooth[available[rows]] = data.smooth[rows]
        data = FeatureSet(data.metrics, smooth[available], data.expected)
        if rows.size:
            scores[available[rows]] = self.operational.detector.selected.score(data, rows)
        self._kept, self._smooth, self._scores = merged, smooth, scores

    @property
    def _reference(self):
        return self.operational.detector.reference

    def _collect(self) -> Collected:
        available = ~self._kept.is_outage
        metrics = self._kept.select(available)
        detector = self.operational.detector.selected
        scores = self._scores[available]
        data = FeatureSet(metrics, self._smooth[available], self._reference.lookup(metrics)[0])
        limits = (self.manifest.start, self.manifest.end)
        return collect_scored(
            Scored(self._kept, data, self._reference, scores, detector.detect(scores), limits, detector.name)
        )

    def _new_steps(self, collected: Collected) -> list[dict]:
        cases = [record.case for record in collected.records]
        steps = []
        for record in collected.records:
            case = record.case
            stages = self._emitted.setdefault(_key(case), {})
            for order, stage in enumerate(STAGES):
                if stage in case.moments and stage not in stages:
                    stages[stage] = assess_stage(self.operational, collected, record, stage, cases)
                    known = record if stage == "final" else self._until_confirmation(record)
                    entry = self._entry(known, stages)
                    steps.append((case.moments[stage].time, case.start, order, entry["id"], entry))
        return [entry for *_, entry in sorted(steps, key=lambda step: step[:4])]

    def _until_confirmation(self, record: Record) -> Record:
        """O alerta como era na confirmacao, mesmo que os dados avaliados agora ja mostrem a continuacao."""
        case = replace(
            record.case,
            end=record.case.confirmed + self.interval,
            moments={"confirmation": record.case.moments["confirmation"]},
        )
        return Record(case, {stage: x for stage, x in record.x.items() if stage == "confirmation"})

    def _entry(self, record: Record, stages: dict[str, dict]) -> dict:
        return anomaly_entry(self.analysis_id, self.manifest, record, dict(stages))

    def _trim(self, collected: Collected) -> None:
        """Descarta o que nenhuma avaliacao futura consulta."""
        cut = np.full(len(self.manifest.cells), int(self._kept.time.max()) - HISTORY)
        spans: dict[int, list[tuple[int, int]]] = {}
        for record in collected.records:
            case = record.case
            spans.setdefault(case.cell, []).append((case.start, case.closes - ALERT_GAP))
        for cell, alerts in spans.items():
            # Um alerta fica inteiro ou sai inteiro: cortado ao meio, pareceria outro, com inicio diferente.
            while split := [start for start, last in alerts if start < cut[cell] <= last]:
                cut[cell] = min(split)
        kept = self._kept.time >= cut[self._kept.cell]
        self._carry = advance_carry(self._carry, self._kept.select(~kept), self._reference)
        self._kept = self._kept.select(kept)
        self._smooth, self._scores = self._smooth[kept], self._scores[kept]
        self._emitted = {key: stages for key, stages in self._emitted.items() if key[2] >= cut[key[0]]}

    def save(self) -> tuple[dict, dict[str, np.ndarray]]:
        """Estado completo, em JSON e arrays. Nada executavel, ao contrario de um pickle."""
        meta = {
            "manifest": asdict(self.manifest),
            "boundary": self.boundary,
            "latest": list(self.latest.items()),
            "ended": sorted(self.ended),
            "counts": dict(self.counts),
            "emitted": [
                [*key, {stage: {**item, "risk": asdict(item["risk"])} for stage, item in stages.items()}]
                for key, stages in self._emitted.items()
            ],
        }
        pending = _metrics(self.manifest, self._pending)
        arrays = {
            "seen": np.packbits(self._seen, axis=1),
            "smooth": self._smooth,
            "scores": self._scores,
            "carry_total": self._carry.total,
            "carry_count": self._carry.count,
        }
        for prefix, metrics in (("kept", self._kept), ("pending", pending)):
            for name in ("cell", "time", "values", "availability"):
                arrays[f"{prefix}_{name}"] = getattr(metrics, name)
        return meta, arrays

    @classmethod
    def load(
        cls, operational: Operational, tolerance: int, meta: dict, arrays: dict[str, np.ndarray]
    ) -> "RunDetector":
        content = meta["manifest"]
        manifest = Manifest(**{**content, "cells": tuple(content["cells"]), "files": tuple(content["files"])})
        run = cls(operational, manifest, tolerance)
        run.boundary = meta["boundary"]
        run.latest = {int(partition): instant for partition, instant in meta["latest"]}
        run.ended = set(meta["ended"])
        run.counts = Counter(meta["counts"])
        run._seen = np.unpackbits(arrays["seen"], axis=1, count=run._seen.shape[1]).astype(bool)
        run._smooth, run._scores = arrays["smooth"], arrays["scores"]
        run._carry = Carry(arrays["carry_total"], arrays["carry_count"])
        fields = ("cell", "time", "values", "availability")
        run._kept = Metrics(manifest, *(arrays[f"kept_{name}"] for name in fields))
        columns = [arrays[f"pending_{name}"].tolist() for name in fields]
        run._pending = [(c, t, tuple(v), a) for c, t, v, a in zip(*columns, strict=True)]
        run._emitted = {
            (cell, rule, start): {
                stage: {**item, "risk": Assessment(**item["risk"])} for stage, item in stages.items()
            }
            for cell, rule, start, stages in meta["emitted"]
        }
        return run


def _key(case: AlertCase) -> tuple[int, str, int]:
    return int(case.cell), case.rule, int(case.start)


def _metrics(manifest: Manifest, rows: list[tuple[int, int, tuple[float, ...], float]]) -> Metrics:
    return Metrics(
        manifest=manifest,
        cell=np.array([row[0] for row in rows], dtype=np.int64),
        time=np.array([row[1] for row in rows], dtype=np.int64),
        values=np.array([row[2] for row in rows], dtype=float).reshape(len(rows), len(INDICATORS)),
        availability=np.array([row[3] for row in rows], dtype=float),
    )


def _concatenate(first: Metrics, second: Metrics) -> Metrics:
    names = ("cell", "time", "values", "availability")
    joined = {name: np.concatenate([getattr(first, name), getattr(second, name)]) for name in names}
    return Metrics(manifest=first.manifest, **joined)
