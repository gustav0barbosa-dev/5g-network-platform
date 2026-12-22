"""create model monitoring: evaluations, inference latency and data drift reports

Revision ID: 8e1f0b6c2a47
Revises: 5d8a3c71e4f9
Create Date: 2026-12-22 12:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = "8e1f0b6c2a47"
down_revision = "5d8a3c71e4f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_inference_stats",
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("inferences", sa.Integer(), nullable=False),
        sa.Column("measurements", sa.Integer(), nullable=False),
        sa.Column("total_seconds", sa.Double(), nullable=False),
        sa.Column("max_seconds", sa.Double(), nullable=False),
        sa.Column("p95_seconds", sa.Double(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "inferences > 0 AND measurements >= 0", name=op.f("ck_model_inference_stats_counts")
        ),
        sa.CheckConstraint(
            "total_seconds >= 0 AND max_seconds >= p95_seconds AND p95_seconds >= 0",
            name=op.f("ck_model_inference_stats_seconds"),
        ),
        sa.CheckConstraint("window_end > window_start", name=op.f("ck_model_inference_stats_window")),
        sa.ForeignKeyConstraint(
            ["model_version_id"],
            ["model_versions.id"],
            name=op.f("fk_model_inference_stats_model_version_id_model_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_inference_stats")),
    )
    op.create_index(
        op.f("ix_model_inference_stats_model_version_id_window_end"),
        "model_inference_stats",
        ["model_version_id", "window_end"],
        unique=False,
    )
    op.create_table(
        "data_drift_reports",
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_run_id", sa.Uuid(), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "indicator", "feature", name="kind", native_enum=False, create_constraint=True, length=20
            ),
            nullable=False,
        ),
        sa.Column("variable", sa.String(length=50), nullable=False),
        sa.Column(
            "metric",
            sa.Enum("psi", "ks", name="metric", native_enum=False, create_constraint=True, length=20),
            nullable=False,
        ),
        sa.Column("reference_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reference_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Double(), nullable=False),
        sa.Column("p_value", sa.Double(), nullable=True),
        sa.Column("threshold", sa.Double(), nullable=False),
        sa.Column("alert", sa.Boolean(), nullable=False),
        sa.Column("reference_count", sa.Integer(), nullable=False),
        sa.Column("current_count", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "current_end > current_start AND reference_end > reference_start",
            name=op.f("ck_data_drift_reports_periods"),
        ),
        sa.CheckConstraint(
            "p_value IS NULL OR (p_value >= 0 AND p_value <= 1)", name=op.f("ck_data_drift_reports_p_value")
        ),
        sa.CheckConstraint(
            "reference_count > 0 AND current_count > 0", name=op.f("ck_data_drift_reports_counts")
        ),
        sa.CheckConstraint("value >= 0 AND threshold > 0", name=op.f("ck_data_drift_reports_value")),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_data_drift_reports_analysis_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["model_version_id"],
            ["model_versions.id"],
            name=op.f("fk_data_drift_reports_model_version_id_model_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["simulation_run_id"],
            ["simulation_runs.id"],
            name=op.f("fk_data_drift_reports_simulation_run_id_simulation_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_drift_reports")),
        sa.UniqueConstraint(
            "analysis_run_id",
            "kind",
            "variable",
            "metric",
            name=op.f("uq_data_drift_reports_analysis_run_id_kind_variable_metric"),
        ),
    )
    op.create_index(
        op.f("ix_data_drift_reports_model_version_id_created_at"),
        "data_drift_reports",
        ["model_version_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_data_drift_reports_simulation_run_id"),
        "data_drift_reports",
        ["simulation_run_id"],
        unique=False,
    )
    op.create_table(
        "model_evaluations",
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_run_id", sa.Uuid(), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(), nullable=False),
        sa.Column(
            "scope",
            sa.Enum("seen", "unseen", name="scope", native_enum=False, create_constraint=True, length=20),
            nullable=False,
        ),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cells", sa.Integer(), nullable=False),
        sa.Column("cell_days", sa.Double(), nullable=False),
        sa.Column("events", sa.Integer(), nullable=False),
        sa.Column("events_detected", sa.Integer(), nullable=False),
        sa.Column("alerts", sa.Integer(), nullable=False),
        sa.Column("false_alerts", sa.Integer(), nullable=False),
        sa.Column("outage_only_alerts", sa.Integer(), nullable=False),
        sa.Column("median_delay_minutes", sa.Double(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("cell_days > 0", name=op.f("ck_model_evaluations_cell_days_positive")),
        sa.CheckConstraint(
            "events >= events_detected AND events_detected >= 0"
            " AND alerts >= false_alerts + outage_only_alerts"
            " AND false_alerts >= 0 AND outage_only_alerts >= 0",
            name=op.f("ck_model_evaluations_counts"),
        ),
        sa.CheckConstraint("period_end > period_start", name=op.f("ck_model_evaluations_period")),
        sa.ForeignKeyConstraint(
            ["analysis_run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_model_evaluations_analysis_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["model_version_id"],
            ["model_versions.id"],
            name=op.f("fk_model_evaluations_model_version_id_model_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["simulation_run_id"],
            ["simulation_runs.id"],
            name=op.f("fk_model_evaluations_simulation_run_id_simulation_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_evaluations")),
        sa.UniqueConstraint(
            "analysis_run_id", "scope", name=op.f("uq_model_evaluations_analysis_run_id_scope")
        ),
    )
    op.create_index(
        op.f("ix_model_evaluations_model_version_id_scope"),
        "model_evaluations",
        ["model_version_id", "scope"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_evaluations_simulation_run_id"),
        "model_evaluations",
        ["simulation_run_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_model_evaluations_simulation_run_id"), table_name="model_evaluations")
    op.drop_index(op.f("ix_model_evaluations_model_version_id_scope"), table_name="model_evaluations")
    op.drop_table("model_evaluations")
    op.drop_index(op.f("ix_data_drift_reports_simulation_run_id"), table_name="data_drift_reports")
    op.drop_index(op.f("ix_data_drift_reports_model_version_id_created_at"), table_name="data_drift_reports")
    op.drop_table("data_drift_reports")
    op.drop_index(
        op.f("ix_model_inference_stats_model_version_id_window_end"), table_name="model_inference_stats"
    )
    op.drop_table("model_inference_stats")
