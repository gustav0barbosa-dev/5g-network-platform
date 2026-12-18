import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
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


class ModelVersion(EntityMixin, Base):
    __tablename__ = "model_versions"

    name: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(50))
    artifact_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)


class AnalysisRun(EntityMixin, Base):
    """started_at e ended_at delimitam o periodo analisado, e nao a hora em que a analise rodou."""

    __tablename__ = "analysis_runs"
    __table_args__ = (CheckConstraint("ended_at > started_at", name="period"),)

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
    content_sha256: Mapped[str] = mapped_column(String(64))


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
