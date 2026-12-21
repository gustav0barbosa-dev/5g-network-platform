"""Regras de incidente, aplicadas em ordem cronologica por celula sobre as avaliacoes de uma analise.

CellTimeline aplica uma avaliacao por vez. A analise em lote passa todas de uma vez; a continua retoma o
estado gravado no banco e passa cada uma quando chega. As regras sao as mesmas, e o resultado tambem.

1. Uma avaliacao justifica incidente quando a classe nao e normal_variation e o score e 25 ou mais.
2. O incidente abre no assessed_at da primeira avaliacao que o justifique (confirmation ou, se so ela, final).
3. Uma anomalia da mesma classe que comece ate 60 minutos depois do fim da anterior entra no mesmo
   incidente.
4. Severidade e risk_score sao os maiores ja observados; a classe e a da avaliacao mais recente.
5. Se final virar normal_variation e nenhuma outra anomalia sustentar o incidente, ele vai para DISMISSED.
6. Toda mudanca gera um evento no historico, com occurred_at no tempo dos dados.

O sistema nunca marca RESOLVED: o fim da anomalia fica no historico, e a decisao e do operador.

Na analise continua o operador pode agir no meio do caminho. Um incidente reconhecido continua recebendo
anomalias (regra 3), mas o sistema nao o descarta mais (regra 5). Um incidente que o operador encerrou nao e
reaberto: uma anomalia nova abre outro.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.modules.analyses.models import SEVERITY_RANK, Classification, Severity, Stage
from app.modules.incidents.models import Actor, IncidentEventType, IncidentStatus

MINIMUM_SCORE = 25.0
JOIN_GAP = timedelta(minutes=60)
ACTIVE = {IncidentStatus.OPEN, IncidentStatus.ACKNOWLEDGED}
STAGE_ORDER = {Stage.CONFIRMATION: 0, Stage.FINAL: 1}


@dataclass(frozen=True)
class AssessmentSpec:
    stage: Stage
    assessed_at: datetime
    classification: Classification
    score: float
    severity: Severity

    @property
    def justifies(self) -> bool:
        return self.classification != Classification.NORMAL_VARIATION and self.score >= MINIMUM_SCORE


@dataclass(frozen=True)
class AnomalySpec:
    id: uuid.UUID
    cell_id: uuid.UUID
    started_at: datetime
    ended_at: datetime
    assessments: tuple[AssessmentSpec, ...]


@dataclass
class PlannedIncident:
    id: uuid.UUID
    cell_id: uuid.UUID
    classification: Classification
    severity: Severity
    risk_score: float
    opened_at: datetime
    status: IncidentStatus = IncidentStatus.OPEN
    closed_at: datetime | None = None
    anomalies: list[uuid.UUID] = field(default_factory=list)
    last_end: datetime | None = None
    sequence: int = 0  # do ultimo evento do historico
    # O que esta execucao acrescentou, e que ainda nao esta no banco.
    added: list[uuid.UUID] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)

    def add(self, anomaly: AnomalySpec) -> None:
        self.anomalies.append(anomaly.id)
        self.added.append(anomaly.id)
        self.last_end = max(self.last_end or anomaly.ended_at, anomaly.ended_at)

    def record(self, event_type: IncidentEventType, when: datetime, details: dict, **extra) -> None:
        self.sequence += 1
        self.events.append(
            {
                "sequence": self.sequence,
                "event_type": event_type,
                "occurred_at": when,
                "actor": Actor.SYSTEM,
                "from_status": extra.get("from_status"),
                "to_status": extra.get("to_status"),
                "note": None,
                "details": details,
            }
        )

    def observe(self, anomaly: AnomalySpec, assessment: AssessmentSpec) -> None:
        """Regra 4: maiores severidade e score, e a classe da avaliacao mais recente."""
        when = assessment.assessed_at
        if assessment.classification != self.classification:
            self.record(
                IncidentEventType.RECLASSIFIED,
                when,
                {"anomaly_id": str(anomaly.id), "from": self.classification, "to": assessment.classification},
            )
            self.classification = assessment.classification
        higher = SEVERITY_RANK[assessment.severity] > SEVERITY_RANK[self.severity]
        if assessment.score > self.risk_score or higher:
            details = {
                "anomaly_id": str(anomaly.id),
                "from_score": self.risk_score,
                "from_severity": self.severity,
            }
            self.risk_score = max(self.risk_score, assessment.score)
            self.severity = max(self.severity, assessment.severity, key=SEVERITY_RANK.__getitem__)
            self.record(
                IncidentEventType.RISK_INCREASED,
                when,
                details | {"to_score": self.risk_score, "to_severity": self.severity},
            )


def plan_incidents(anomalies: list[AnomalySpec]) -> list[PlannedIncident]:
    by_cell: dict[uuid.UUID, list[AnomalySpec]] = defaultdict(list)
    for anomaly in anomalies:
        by_cell[anomaly.cell_id].append(anomaly)
    planned = []
    for cell_id in sorted(by_cell):
        planned += _plan_cell(by_cell[cell_id])
    return planned


def _plan_cell(anomalies: list[AnomalySpec]) -> list[PlannedIncident]:
    order = sorted(
        ((anomaly, assessment) for anomaly in anomalies for assessment in anomaly.assessments),
        key=lambda item: (item[1].assessed_at, item[0].started_at, STAGE_ORDER[item[1].stage], item[0].id),
    )
    timeline = CellTimeline()
    for anomaly, assessment in order:
        timeline.apply(anomaly, assessment)
    return timeline.incidents


class CellTimeline:
    """Incidentes de uma celula, do mais antigo ao mais recente, e a ultima avaliacao das anomalias deles."""

    def __init__(
        self,
        incidents: list[PlannedIncident] | None = None,
        latest: dict[uuid.UUID, AssessmentSpec] | None = None,
    ) -> None:
        self.incidents = incidents or []
        self._latest = latest or {}
        self._member = {anomaly: incident for incident in self.incidents for anomaly in incident.anomalies}

    def apply(self, anomaly: AnomalySpec, assessment: AssessmentSpec) -> None:
        """As avaliacoes precisam chegar em ordem cronologica."""
        incident = self._member.get(anomaly.id)
        self._latest[anomaly.id] = assessment
        if incident is not None:
            # A anomalia pode ter crescido desde a avaliacao anterior.
            incident.last_end = max(incident.last_end, anomaly.ended_at)
            _update(incident, anomaly, assessment, self._latest)
        elif assessment.justifies:
            incident = _join_or_open(self.incidents, anomaly, assessment)
            self._member[anomaly.id] = incident
            if assessment.stage == Stage.FINAL:
                _ended(incident, anomaly, assessment)


def _join_or_open(
    incidents: list[PlannedIncident], anomaly: AnomalySpec, assessment: AssessmentSpec
) -> PlannedIncident:
    current = incidents[-1] if incidents else None
    joins = (
        current is not None
        and current.status in ACTIVE
        and current.classification == assessment.classification
        and anomaly.started_at <= current.last_end + JOIN_GAP
    )
    if joins:
        current.add(anomaly)
        current.record(
            IncidentEventType.ANOMALY_ADDED,
            assessment.assessed_at,
            {"anomaly_id": str(anomaly.id), "stage": assessment.stage, "score": assessment.score},
        )
        current.observe(anomaly, assessment)
        return current
    incident = PlannedIncident(
        id=uuid.uuid4(),
        cell_id=anomaly.cell_id,
        classification=assessment.classification,
        severity=assessment.severity,
        risk_score=assessment.score,
        opened_at=assessment.assessed_at,
    )
    incident.add(anomaly)
    incident.record(
        IncidentEventType.OPENED,
        assessment.assessed_at,
        {
            "anomaly_id": str(anomaly.id),
            "stage": assessment.stage,
            "classification": assessment.classification,
            "score": assessment.score,
            "severity": assessment.severity,
        },
        to_status=IncidentStatus.OPEN,
    )
    incidents.append(incident)
    return incident


def _update(
    incident: PlannedIncident,
    anomaly: AnomalySpec,
    assessment: AssessmentSpec,
    latest: dict[uuid.UUID, AssessmentSpec],
) -> None:
    if assessment.classification != Classification.NORMAL_VARIATION:
        incident.observe(anomaly, assessment)
    if assessment.stage == Stage.FINAL:
        _ended(incident, anomaly, assessment)
    if assessment.stage == Stage.FINAL and assessment.classification == Classification.NORMAL_VARIATION:
        # Regra 5: so descarta se nenhuma outra anomalia do incidente ainda o sustenta.
        others = [latest[other] for other in incident.anomalies if other != anomaly.id and other in latest]
        if incident.status == IncidentStatus.OPEN and not any(item.justifies for item in others):
            incident.status = IncidentStatus.DISMISSED
            incident.closed_at = assessment.assessed_at
            incident.record(
                IncidentEventType.STATUS_CHANGED,
                assessment.assessed_at,
                {"anomaly_id": str(anomaly.id), "reason": "avaliação final como normal_variation"},
                from_status=IncidentStatus.OPEN,
                to_status=IncidentStatus.DISMISSED,
            )


def _ended(incident: PlannedIncident, anomaly: AnomalySpec, assessment: AssessmentSpec) -> None:
    incident.record(
        IncidentEventType.ANOMALY_ENDED,
        assessment.assessed_at,
        {"anomaly_id": str(anomaly.id), "ended_at": anomaly.ended_at.isoformat()},
    )
