"""Desempenho de cada versao de modelo: avaliacao contra o gabarito, latencia de inferencia e drift.

Tudo aqui e derivado: o analytics calcula e envia, e reenviar substitui. Dados sinteticos.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum


class EvaluationScope(StrEnum):
    SEEN = "seen"  # periodo de treino ou validacao da simulacao do treino
    UNSEEN = "unseen"  # todo o resto: depois da validacao, ou outra simulacao


class ModelEvaluation(EntityMixin, Base):
    """Contagens por alerta e por evento de uma analise, em um escopo. As razoes saem delas, na leitura."""

    __tablename__ = "model_evaluations"
    __table_args__ = (
        UniqueConstraint("analysis_run_id", "scope"),
        CheckConstraint("period_end > period_start", name="period"),
        CheckConstraint("cell_days > 0", name="cell_days_positive"),
        CheckConstraint(
            "events >= events_detected AND events_detected >= 0"
            " AND alerts >= false_alerts + outage_only_alerts"
            " AND false_alerts >= 0 AND outage_only_alerts >= 0",
            name="counts",
        ),
        Index(None, "model_version_id", "scope"),
    )

    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("simulation_runs.id", ondelete="CASCADE"), index=True
    )
    scope: Mapped[EvaluationScope] = mapped_column(string_enum(EvaluationScope, "scope"))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cells: Mapped[int]
    cell_days: Mapped[float]
    events: Mapped[int]
    events_detected: Mapped[int]
    alerts: Mapped[int]
    false_alerts: Mapped[int]
    outage_only_alerts: Mapped[int]
    median_delay_minutes: Mapped[float | None]


class ModelInferenceStat(EntityMixin, Base):
    """Uma janela de tempo do detector continuo com uma versao. O id vem do detector: reenviar nao duplica."""

    __tablename__ = "model_inference_stats"
    __table_args__ = (
        CheckConstraint("window_end > window_start", name="window"),
        CheckConstraint("inferences > 0 AND measurements >= 0", name="counts"),
        CheckConstraint(
            "total_seconds >= 0 AND max_seconds >= p95_seconds AND p95_seconds >= 0", name="seconds"
        ),
        Index(None, "model_version_id", "window_end"),
    )

    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    inferences: Mapped[int]  # passos de avaliacao do detector com medicoes novas
    measurements: Mapped[int]  # medicoes avaliadas nesses passos
    total_seconds: Mapped[float]
    max_seconds: Mapped[float]
    p95_seconds: Mapped[float]


class DriftKind(StrEnum):
    INDICATOR = "indicator"  # o valor medido
    FEATURE = "feature"  # o desvio sazonal suavizado, que entra no detector


class DriftMetric(StrEnum):
    PSI = "psi"
    KS = "ks"


class DataDriftReport(EntityMixin, Base):
    """Uma variavel, uma metrica: o periodo de uma analise contra o periodo de treino do modelo dela."""

    __tablename__ = "data_drift_reports"
    __table_args__ = (
        UniqueConstraint("analysis_run_id", "kind", "variable", "metric"),
        CheckConstraint("current_end > current_start AND reference_end > reference_start", name="periods"),
        CheckConstraint("reference_count > 0 AND current_count > 0", name="counts"),
        CheckConstraint("value >= 0 AND threshold > 0", name="value"),
        CheckConstraint("p_value IS NULL OR (p_value >= 0 AND p_value <= 1)", name="p_value"),
        Index(None, "model_version_id", "created_at"),
    )

    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("simulation_runs.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[DriftKind] = mapped_column(string_enum(DriftKind, "kind"))
    variable: Mapped[str] = mapped_column(String(50))
    metric: Mapped[DriftMetric] = mapped_column(string_enum(DriftMetric, "metric"))
    reference_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reference_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float]
    p_value: Mapped[float | None]
    threshold: Mapped[float]
    alert: Mapped[bool]
    reference_count: Mapped[int]
    current_count: Mapped[int]
