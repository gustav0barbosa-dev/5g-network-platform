"""create seasonal references and simulation sessions

Revision ID: 9b2e47d05c13
Revises: 3f0c6b1d8e27
Create Date: 2026-12-21 11:00:00
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "9b2e47d05c13"
down_revision = "3f0c6b1d8e27"
branch_labels = None
depends_on = None

STATUSES = ("REQUESTED", "RUNNING", "STOPPING", "STOPPED", "COMPLETED", "FAILED")


def _entity() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "seasonal_references",
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("cell_id", sa.Uuid(), nullable=False),
        sa.Column("timezone", sa.String(length=50), nullable=False),
        sa.Column("median", postgresql.JSONB(), nullable=False),
        sa.Column("scale", postgresql.JSONB(), nullable=False),
        *_entity(),
        sa.ForeignKeyConstraint(
            ["cell_id"], ["cells.id"], name=op.f("fk_seasonal_references_cell_id_cells"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["model_version_id"],
            ["model_versions.id"],
            name=op.f("fk_seasonal_references_model_version_id_model_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_seasonal_references")),
        sa.UniqueConstraint(
            "model_version_id", "cell_id", name=op.f("uq_seasonal_references_model_version_id_cell_id")
        ),
    )
    op.create_index(op.f("ix_seasonal_references_cell_id"), "seasonal_references", ["cell_id"])
    op.create_table(
        "simulation_sessions",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("speed", sa.Float(), nullable=False),
        sa.Column("hours", sa.Float(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(*STATUSES, name="status", native_enum=False, create_constraint=True, length=20),
            nullable=False,
        ),
        sa.Column("requested_by", sa.String(length=50), nullable=False),
        sa.Column("simulation_run_id", sa.Uuid(), nullable=True),
        sa.Column("cell_codes", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("data_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent", sa.Integer(), server_default="0", nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        *_entity(),
        sa.CheckConstraint("speed > 0", name=op.f("ck_simulation_sessions_speed_positive")),
        sa.CheckConstraint("hours > 0", name=op.f("ck_simulation_sessions_hours_positive")),
        sa.ForeignKeyConstraint(
            ["simulation_run_id"],
            ["simulation_runs.id"],
            name=op.f("fk_simulation_sessions_simulation_run_id_simulation_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_simulation_sessions")),
    )
    op.create_index(
        op.f("ix_simulation_sessions_simulation_run_id"), "simulation_sessions", ["simulation_run_id"]
    )
    op.create_index(
        "uq_simulation_sessions_one_active",
        "simulation_sessions",
        [sa.text("(true)")],
        unique=True,
        postgresql_where=sa.text("status IN ('REQUESTED', 'RUNNING', 'STOPPING')"),
    )
    # As consultas de novidades do painel, a cada segundo.
    op.create_index(op.f("ix_risk_assessments_created_at"), "risk_assessments", ["created_at"])
    op.create_index(op.f("ix_incidents_updated_at"), "incidents", ["updated_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_incidents_updated_at"), table_name="incidents")
    op.drop_index(op.f("ix_risk_assessments_created_at"), table_name="risk_assessments")
    op.drop_table("simulation_sessions")
    op.drop_table("seasonal_references")
