import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum


class Classification(StrEnum):
    CONGESTION = "congestion"
    INTERFERENCE = "interference"
    BACKHAUL_DEGRADATION = "backhaul_degradation"
    NORMAL_VARIATION = "normal_variation"
    OUTAGE = "outage"


class Stage(StrEnum):
    CONFIRMATION = "confirmation"
    FINAL = "final"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


SEVERITY_RANK = {severity: rank for rank, severity in enumerate(Severity)}


class ExplanationMethod(StrEnum):
    SEASONAL_DEVIATION = "seasonal_deviation"
    SHAP = "shap"
    RULES = "rules"


class AnalysisMode(StrEnum):
    BATCH = "batch"
    STREAM = "stream"


class AnalysisStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"


class ModelStatus(StrEnum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    RETIRED = "retired"


class ModelVersion(EntityMixin, Base):
    """Um artefato operacional, pelo SHA-256 do metadata.json dele.

    A linha nasce candidata, por `network_analytics register` ou pela primeira analise que a usa.
    So uma versao registrada (com dataset de treino, metricas de validacao e politica de risco) pode ser
    promovida.
    """

    __tablename__ = "model_versions"
    __table_args__ = (
        CheckConstraint(
            "(registered_at IS NULL) = (training_dataset_sha256 IS NULL)"
            " AND (registered_at IS NULL) = (training_simulation_run_id IS NULL)"
            " AND (registered_at IS NULL) = (validation IS NULL)"
            " AND (registered_at IS NULL) = (risk_policy_version IS NULL)",
            name="registration_complete",
        ),
        CheckConstraint("status = 'candidate' OR registered_at IS NOT NULL", name="registered_before_use"),
        # Um unico modelo ativo, garantido pelo banco.
        Index(
            "uq_model_versions_one_active",
            text("(true)"),
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(50))
    artifact_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[ModelStatus] = mapped_column(
        string_enum(ModelStatus, "status"),
        default=ModelStatus.CANDIDATE,
        server_default=ModelStatus.CANDIDATE,
    )
    # SHA-256 da lista "hash  arquivo" dos arquivos do dataset de treino, ordenada, como a do sha256sum.
    training_dataset_sha256: Mapped[str | None] = mapped_column(String(64))
    training_simulation_run_id: Mapped[uuid.UUID | None]
    validation: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    risk_policy_version: Mapped[str | None] = mapped_column(String(20))
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelEventType(StrEnum):
    REGISTERED = "registered"
    PROMOTED = "promoted"
    RETIRED = "retired"


class ModelVersionEvent(EntityMixin, Base):
    """Historico de cada versao. occurred_at e o tempo real do servidor."""

    __tablename__ = "model_version_events"
    __table_args__ = (
        UniqueConstraint("model_version_id", "sequence"),
        CheckConstraint("sequence >= 1", name="sequence"),
        Index(None, "occurred_at"),
    )

    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    sequence: Mapped[int]
    event_type: Mapped[ModelEventType] = mapped_column(string_enum(ModelEventType, "event_type"))
    from_status: Mapped[ModelStatus | None] = mapped_column(string_enum(ModelStatus, "from_status"))
    to_status: Mapped[ModelStatus] = mapped_column(string_enum(ModelStatus, "to_status"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    username: Mapped[str] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)


class AnalysisRun(EntityMixin, Base):
    """started_at e ended_at delimitam o periodo analisado, e nao a hora em que a analise rodou.

    Em lote, a analise chega inteira e nao muda. Continua (stream), ela cresce ate ser concluida.
    """

    __tablename__ = "analysis_runs"
    __table_args__ = (
        CheckConstraint("ended_at > started_at", name="period"),
        CheckConstraint("(mode = 'batch') = (content_sha256 IS NOT NULL)", name="content_only_for_batch"),
        CheckConstraint("mode = 'stream' OR status = 'completed'", name="batch_is_completed"),
    )

    model_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_versions.id", ondelete="RESTRICT"), index=True
    )
    simulation_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("simulation_runs.id", ondelete="RESTRICT"), index=True
    )
    risk_policy_version: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # SHA-256 do conteudo recebido: diferencia o reenvio identico (200) do conflito (409).
    # Nulo na analise continua, cujo conteudo e conferido anomalia por anomalia.
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    mode: Mapped[AnalysisMode] = mapped_column(
        string_enum(AnalysisMode, "mode"), default=AnalysisMode.BATCH, server_default=AnalysisMode.BATCH
    )
    status: Mapped[AnalysisStatus] = mapped_column(
        string_enum(AnalysisStatus, "status"),
        default=AnalysisStatus.COMPLETED,
        server_default=AnalysisStatus.COMPLETED,
    )


class Anomaly(EntityMixin, Base):
    """Alerta de um detector ou da regra de outage, em [started_at, ended_at)."""

    __tablename__ = "anomalies"
    __table_args__ = (
        CheckConstraint("confirmed_at >= started_at", name="confirmed_after_start"),
        CheckConstraint("ended_at > started_at", name="period"),
        CheckConstraint("(rule = 'outage') = (max_score IS NULL)", name="max_score_only_for_detectors"),
        Index(None, "analysis_run_id", "cell_id", "started_at"),
        Index(None, "analysis_run_id", "started_at"),
    )

    analysis_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    cell_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cells.id", ondelete="RESTRICT"), index=True)
    rule: Mapped[str] = mapped_column(String(30))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    max_score: Mapped[float | None]


class RiskAssessment(EntityMixin, Base):
    __tablename__ = "risk_assessments"
    __table_args__ = (
        UniqueConstraint("anomaly_id", "stage"),
        CheckConstraint("score >= 0 AND score <= 100", name="score_range"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        *(
            CheckConstraint(f"{name} >= 0 AND {name} <= 1", name=f"{name}_range")
            for name in ("deviation", "affected_indicators", "persistence", "user_impact")
        ),
        CheckConstraint("spread IS NULL OR (spread >= 0 AND spread <= 1)", name="spread_range"),
        Index(None, "classification", "score"),
        Index(None, "created_at"),
    )

    anomaly_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("anomalies.id", ondelete="CASCADE"))
    stage: Mapped[Stage] = mapped_column(string_enum(Stage, "stage"))
    assessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    classification: Mapped[Classification] = mapped_column(string_enum(Classification, "classification"))
    confidence: Mapped[float | None]
    score: Mapped[float]
    severity: Mapped[Severity] = mapped_column(string_enum(Severity, "severity"))
    deviation: Mapped[float]
    affected_indicators: Mapped[float]
    persistence: Mapped[float]
    user_impact: Mapped[float]
    spread: Mapped[float | None]


class Explanation(EntityMixin, Base):
    __tablename__ = "explanations"

    anomaly_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("anomalies.id", ondelete="CASCADE"), index=True)
    method: Mapped[ExplanationMethod] = mapped_column(string_enum(ExplanationMethod, "method"))
    stage: Mapped[Stage] = mapped_column(string_enum(Stage, "stage"))
    factors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    summary: Mapped[str] = mapped_column(Text)
