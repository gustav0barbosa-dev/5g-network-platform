"""Alertas como exemplos de classificacao, avaliados em dois momentos com dados somente ate cada um.

confirmation: na segunda medicao detectada, quando o alerta passa a existir.
final: 15 minutos depois da ultima medicao detectada, quando ja se sabe que o alerta terminou.
"""

from dataclasses import dataclass

import numpy as np

from network_analytics.artifact import Artifact
from network_analytics.dataset import INDICATORS, MINUTE, OUTAGE, Event, Metrics, in_range
from network_analytics.detection import network_reference
from network_analytics.evaluation import ALERT_GAP, build_alerts
from network_analytics.features import FeatureSet, SeasonalReference, build_features

STAGES = ("confirmation", "final")
CLASSES = ("congestion", "interference", "backhaul_degradation", "normal_variation")
NORMAL = "normal_variation"
REAL_CLASSES = CLASSES[:3]
# Variaveis do classificador. Nada de celula, data, hora ou gabarito.
VARIABLES = (*(f"deviation_{name}" for name in INDICATORS), "max_score", "detections", "minutes")


@dataclass(frozen=True)
class Scored:
    """Um dataset pontuado pelo detector do artefato, com deteccoes so dentro de `limits`."""

    metrics: Metrics  # todas as medicoes carregadas, inclusive outage
    data: FeatureSet  # medicoes disponiveis e suas features
    reference: SeasonalReference
    scores: np.ndarray  # por linha de data
    detected: np.ndarray
    limits: tuple[int, int]
    rule: str

    @property
    def data_end(self) -> int:
        """Ate onde ha dados: o fim do periodo ou o fim da ultima medicao carregada."""
        last = int(self.metrics.time.max()) + self.metrics.manifest.interval_minutes * MINUTE
        return min(self.limits[1], last) if len(self.metrics) else self.limits[0]


@dataclass(frozen=True)
class Moment:
    stage: str
    time: int  # instante da avaliacao
    rows: np.ndarray  # linhas detectadas ate o instante (em data, ou em metrics para outage)


@dataclass(frozen=True)
class AlertCase:
    cell: int
    rule: str  # detector ou "outage"
    start: int
    confirmed: int
    end: int  # fim da ultima medicao detectada
    closes: int  # ultima medicao detectada + 15 minutos
    rows: np.ndarray
    moments: dict[str, Moment]

    @property
    def is_outage(self) -> bool:
        return self.rule == OUTAGE

    def open_at(self, instant: int) -> bool:
        """Ja confirmado e ainda nao encerrado naquele instante."""
        return self.confirmed <= instant < self.closes


def score_period(
    artifact: Artifact, metrics: Metrics, limits: tuple[int, int], *, new_network: bool
) -> Scored:
    reference = network_reference(metrics, artifact, new_network)
    data = build_features(metrics, reference)
    detector = artifact.selected
    inside = in_range(data.metrics.time, limits)
    scores = np.full(len(data.metrics), np.nan)
    scores[inside] = detector.score(data, np.flatnonzero(inside))
    detected = detector.detect(scores)  # NaN fora do periodo nunca e detectado
    return Scored(metrics, data, reference, scores, detected, limits, detector.name)


def build_cases(scored: Scored) -> list[AlertCase]:
    """Alertas do detector e da regra de outage, ordenados pela confirmacao."""
    interval = scored.metrics.manifest.interval_minutes * MINUTE
    data, metrics = scored.data.metrics, scored.metrics
    outage = metrics.is_outage & in_range(metrics.time, scored.limits)
    cases = [
        _case(alert, scored.rule, data.time, scored.data_end)
        for alert in build_alerts(data.cell, data.time, scored.detected, interval)
    ]
    cases += [
        _case(alert, OUTAGE, metrics.time, scored.data_end)
        for alert in build_alerts(metrics.cell, metrics.time, outage, interval)
    ]
    return sorted(cases, key=lambda case: (case.confirmed, case.cell, case.rule))


def _case(alert, rule: str, time: np.ndarray, data_end: int) -> AlertCase:
    rows = alert.rows
    closes = int(time[rows[-1]]) + ALERT_GAP
    moments = {"confirmation": Moment("confirmation", alert.confirmed, rows[:2])}
    # So ha avaliacao final quando todos os dados ate o encerramento ja chegaram.
    if closes < data_end:
        moments["final"] = Moment("final", closes, rows)
    return AlertCase(alert.cell, rule, alert.start, alert.confirmed, alert.end, closes, rows, moments)


def variables(scored: Scored, case: AlertCase, stage: str) -> np.ndarray:
    """Media dos desvios sazonais com sinal, maior pontuacao, deteccoes e minutos desde o inicio.

    Desvio desconhecido fica NaN; o XGBoost trata NaN nativamente.
    """
    moment = case.moments[stage]
    deviation = _mean_known(scored.data.smooth[moment.rows])
    extra = [
        float(np.nanmax(scored.scores[moment.rows])),
        float(moment.rows.size),
        (moment.time - case.start) / MINUTE,
    ]
    return np.concatenate([deviation, extra])


def label(case: AlertCase, events: list[Event]) -> str | None:
    """Classe do evento com maior sobreposicao; normal_variation sem evento; None se so cruza outage."""
    overlaps = {}
    for event in events:
        if event.cell == case.cell and event.start < case.end and case.start < event.end:
            overlap = min(event.end, case.end) - max(event.start, case.start)
            overlaps[event] = overlap
    real = {event: overlap for event, overlap in overlaps.items() if event.event_type != OUTAGE}
    if real:
        # Empate: o evento que comecou primeiro.
        return max(real, key=lambda event: (real[event], -event.start)).event_type
    return None if overlaps else NORMAL


def matched_event(case: AlertCase, events: list[Event]) -> Event | None:
    """O evento que deu o rotulo, para os recortes por severidade e duracao."""
    best = None
    for event in events:
        if event.event_type == OUTAGE or event.cell != case.cell:
            continue
        overlap = min(event.end, case.end) - max(event.start, case.start)
        if overlap > 0 and (best is None or (overlap, -event.start) > best[0]):
            best = ((overlap, -event.start), event)
    return best[1] if best else None


def _mean_known(values: np.ndarray) -> np.ndarray:
    known = ~np.isnan(values)
    count = known.sum(axis=0)
    total = np.where(known, values, 0).sum(axis=0)
    return np.divide(total, count, out=np.full(values.shape[1], np.nan), where=count > 0)
