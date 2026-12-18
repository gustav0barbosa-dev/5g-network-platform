"""add stream analyses

Revision ID: 7c4d1f0a9b52
Revises: 2171e8600b3d
Create Date: 2026-12-18 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = "7c4d1f0a9b52"
down_revision = "2171e8600b3d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # As analises que ja existem sao todas em lote e completas.
    op.add_column(
        "analysis_runs",
        sa.Column(
            "mode",
            sa.Enum("batch", "stream", name="mode", native_enum=False, create_constraint=True, length=20),
            server_default="batch",
            nullable=False,
        ),
    )
    op.add_column(
        "analysis_runs",
        sa.Column(
            "status",
            sa.Enum(
                "running", "completed", name="status", native_enum=False, create_constraint=True, length=20
            ),
            server_default="completed",
            nullable=False,
        ),
    )
    op.alter_column("analysis_runs", "content_sha256", existing_type=sa.String(length=64), nullable=True)
    op.create_check_constraint(
        op.f("ck_analysis_runs_content_only_for_batch"),
        "analysis_runs",
        "(mode = 'batch') = (content_sha256 IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_analysis_runs_batch_is_completed"),
        "analysis_runs",
        "mode = 'stream' OR status = 'completed'",
    )


def downgrade() -> None:
    # O esquema anterior nao representa analises continuas: elas sao excluidas, com anomalias e incidentes.
    op.execute("DELETE FROM analysis_runs WHERE mode = 'stream'")
    op.drop_constraint(op.f("ck_analysis_runs_batch_is_completed"), "analysis_runs", type_="check")
    op.drop_constraint(op.f("ck_analysis_runs_content_only_for_batch"), "analysis_runs", type_="check")
    op.alter_column("analysis_runs", "content_sha256", existing_type=sa.String(length=64), nullable=False)
    op.drop_column("analysis_runs", "status")
    op.drop_column("analysis_runs", "mode")
