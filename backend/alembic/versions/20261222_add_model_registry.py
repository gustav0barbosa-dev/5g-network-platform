"""add model registry: status, registration and history of model versions

Revision ID: 5d8a3c71e4f9
Revises: 9b2e47d05c13
Create Date: 2026-12-22 09:00:00
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "5d8a3c71e4f9"
down_revision = "9b2e47d05c13"
branch_labels = None
depends_on = None

STATUSES = ("candidate", "active", "retired")
EVENT_TYPES = ("registered", "promoted", "retired")


def _status(name: str) -> sa.Enum:
    return sa.Enum(*STATUSES, name=name, native_enum=False, create_constraint=True, length=20)


def upgrade() -> None:
    # As versoes que ja existem nasceram das analises: ficam candidatas e sem registro.
    op.add_column(
        "model_versions", sa.Column("status", _status("status"), server_default="candidate", nullable=False)
    )
    op.add_column("model_versions", sa.Column("training_dataset_sha256", sa.String(length=64), nullable=True))
    op.add_column("model_versions", sa.Column("training_simulation_run_id", sa.Uuid(), nullable=True))
    op.add_column("model_versions", sa.Column("validation", postgresql.JSONB(), nullable=True))
    op.add_column("model_versions", sa.Column("risk_policy_version", sa.String(length=20), nullable=True))
    op.add_column("model_versions", sa.Column("registered_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_model_versions_registration_complete"),
        "model_versions",
        "(registered_at IS NULL) = (training_dataset_sha256 IS NULL)"
        " AND (registered_at IS NULL) = (training_simulation_run_id IS NULL)"
        " AND (registered_at IS NULL) = (validation IS NULL)"
        " AND (registered_at IS NULL) = (risk_policy_version IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_model_versions_registered_before_use"),
        "model_versions",
        "status = 'candidate' OR registered_at IS NOT NULL",
    )
    op.create_index(
        "uq_model_versions_one_active",
        "model_versions",
        [sa.text("(true)")],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "model_version_events",
        sa.Column("model_version_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "event_type",
            sa.Enum(*EVENT_TYPES, name="event_type", native_enum=False, create_constraint=True, length=20),
            nullable=False,
        ),
        sa.Column("from_status", _status("from_status"), nullable=True),
        sa.Column("to_status", _status("to_status"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("sequence >= 1", name=op.f("ck_model_version_events_sequence")),
        sa.ForeignKeyConstraint(
            ["model_version_id"],
            ["model_versions.id"],
            name=op.f("fk_model_version_events_model_version_id_model_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_version_events")),
        sa.UniqueConstraint(
            "model_version_id", "sequence", name=op.f("uq_model_version_events_model_version_id_sequence")
        ),
    )
    op.create_index(op.f("ix_model_version_events_occurred_at"), "model_version_events", ["occurred_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_model_version_events_occurred_at"), table_name="model_version_events")
    op.drop_table("model_version_events")
    op.drop_index("uq_model_versions_one_active", table_name="model_versions")
    op.drop_constraint(op.f("ck_model_versions_registered_before_use"), "model_versions", type_="check")
    op.drop_constraint(op.f("ck_model_versions_registration_complete"), "model_versions", type_="check")
    for column in (
        "registered_at",
        "risk_policy_version",
        "validation",
        "training_simulation_run_id",
        "training_dataset_sha256",
        "status",
    ):
        op.drop_column("model_versions", column)
