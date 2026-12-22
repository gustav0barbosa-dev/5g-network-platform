from sqlalchemy import inspect

from alembic import command
from app.infrastructure.database.session import engine


def test_migrations_match_models(alembic_config, migrated_database):
    # Falha se alguem alterar um modelo sem criar a migracao correspondente.
    command.check(alembic_config)


def test_migrations_are_reversible(alembic_config, migrated_database):
    command.downgrade(alembic_config, "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    command.upgrade(alembic_config, "head")
    assert {
        "regions",
        "cells",
        "simulation_runs",
        "simulation_events",
        "network_metrics",
        "ingestion_batches",
        "ingestion_rejections",
        "model_versions",
        "analysis_runs",
        "anomalies",
        "risk_assessments",
        "explanations",
        "incidents",
        "incident_anomalies",
        "incident_events",
        "users",
        "seasonal_references",
        "simulation_sessions",
        "model_version_events",
        "model_evaluations",
        "model_inference_stats",
        "data_drift_reports",
        "worker_heartbeats",
    } <= set(inspect(engine).get_table_names())
