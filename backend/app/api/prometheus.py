"""/metrics no formato Prometheus: as metricas do processo e, lidas do banco a cada coleta, as do modelo.

Fica fora de /api/v1 e sem autenticacao, como /health: o Prometheus coleta sem token. A porta da API so e
publicada em 127.0.0.1 no Compose.
"""

import logging
from collections.abc import Iterator

from fastapi import APIRouter, Response
from prometheus_client import REGISTRY, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.infrastructure.database.session import SessionDep
from app.modules.analyses.models import ModelEventType, ModelStatus, ModelVersion, ModelVersionEvent
from app.modules.model_monitoring.models import DataDriftReport, ModelInferenceStat
from app.modules.model_monitoring.service import performance
from app.modules.workers.service import list_workers

logger = logging.getLogger(__name__)
router = APIRouter()

# O par nome e versao nao e unico; o inicio do SHA-256 do artefato e.
MODEL = ["model", "version", "artifact"]
RATES = {
    "precision": "Alertas certos sobre alertas (por alerta), somando as análises avaliadas",
    "recall": "Eventos do gabarito detectados (por evento), somando as análises avaliadas",
    "f1": "F1 por alerta e por evento; não comparável ao F1 por medição da Etapa 3",
    "false_alerts_per_cell_day": "Alertas falsos por célula e por dia",
}


class Database:
    """Coletor de uma coleta: le o banco pela sessao da requisicao."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def collect(self) -> Iterator[Metric]:
        up = GaugeMetricFamily("ni_database_up", "1 se o banco respondeu nesta coleta")
        try:
            families = list(self._families())
        except SQLAlchemyError:
            logger.exception("Métricas do banco indisponíveis")
            self.session.rollback()
            families = []
        up.add_metric([], 1 if families else 0)
        yield up
        yield from families

    def _families(self) -> Iterator[Metric]:
        session = self.session
        versions = session.scalars(select(ModelVersion).order_by(ModelVersion.created_at)).all()
        labels = {item.id: [item.name, item.version, item.artifact_sha256[:12]] for item in versions}

        active = GaugeMetricFamily("ni_model_active", "1 na versão ativa do modelo", labels=MODEL)
        for item in versions:
            if item.status == ModelStatus.ACTIVE:
                active.add_metric(labels[item.id], 1)
        yield active

        promotions = CounterMetricFamily("ni_model_promotions", "Promoções registradas no histórico")
        promotions.add_metric(
            [],
            session.scalar(
                select(func.count())
                .select_from(ModelVersionEvent)
                .where(ModelVersionEvent.event_type == ModelEventType.PROMOTED)
            ),
        )
        yield promotions

        rates = {
            name: GaugeMetricFamily(f"ni_model_{name}", text, labels=[*MODEL, "scope"])
            for name, text in RATES.items()
        }
        drift = GaugeMetricFamily(
            "ni_data_drift_value",
            "PSI ou KS da análise mais recente de cada versão, contra o período de treino",
            labels=[*MODEL, "kind", "variable", "metric"],
        )
        drift_alerts = GaugeMetricFamily(
            "ni_data_drift_alerts",
            "Variáveis com drift acima do limiar, na análise mais recente",
            labels=MODEL,
        )
        for item in versions:
            summary = performance(session, item.id)
            for scope, values in summary.scopes.items():
                for name, family in rates.items():
                    value = getattr(values, name)
                    if value is not None:
                        family.add_metric([*labels[item.id], scope.value], value)
            if summary.drift is not None:
                drift_alerts.add_metric(labels[item.id], len(summary.drift.variables_with_alert))
                reports = session.scalars(
                    select(DataDriftReport).where(
                        DataDriftReport.analysis_run_id == summary.drift.analysis_run_id
                    )
                )
                for report in reports:
                    drift.add_metric(
                        [*labels[item.id], report.kind.value, report.variable, report.metric.value],
                        report.value,
                    )
        yield from rates.values()
        yield drift
        yield drift_alerts

        latest = GaugeMetricFamily(
            "ni_inference_p95_seconds",
            "p95 do tempo por passo de avaliação, na janela mais recente enviada pelo detector",
            labels=MODEL,
        )
        s = ModelInferenceStat
        windows = session.execute(
            select(s.model_version_id, s.p95_seconds)
            .ext(distinct_on(s.model_version_id))
            .order_by(s.model_version_id, s.window_end.desc())
        )
        for model_id, p95 in windows:
            latest.add_metric(labels[model_id], p95)
        yield latest

        age = GaugeMetricFamily(
            "ni_worker_heartbeat_age_seconds",
            "Segundos desde o último sinal de cada processo",
            labels=["worker"],
        )
        alive = GaugeMetricFamily("ni_worker_alive", "1 se o sinal é recente", labels=["worker"])
        for worker in list_workers(session):
            age.add_metric([worker.name], worker.age_seconds)
            alive.add_metric([worker.name], 1 if worker.alive else 0)
        yield age
        yield alive


@router.get("/metrics", include_in_schema=False)
def metrics(session: SessionDep) -> Response:
    body = generate_latest(REGISTRY) + generate_latest(Database(session))
    return Response(body, media_type=CONTENT_TYPE_LATEST)
