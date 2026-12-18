import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base, EntityMixin, string_enum
from app.modules.metrics.contracts import MetricSource


class NetworkMetric(EntityMixin, Base):
    """NetworkMetricEvent persistido. Os CHECKs repetem os limites do contrato; um teste compara os dois."""

    __tablename__ = "network_metrics"
    __table_args__ = (
        # NULLS NOT DISTINCT: sem isso, medicoes sem simulacao nunca seriam consideradas duplicadas.
        # Serve tambem de indice para consultas por celula e periodo.
        UniqueConstraint("cell_id", "timestamp", "simulation_run_id", postgresql_nulls_not_distinct=True),
        CheckConstraint("rsrp BETWEEN -156 AND -31", name="rsrp_range"),
        CheckConstraint("sinr BETWEEN -23 AND 40", name="sinr_range"),
        CheckConstraint("throughput_dl BETWEEN 0 AND 20000", name="throughput_dl_range"),
        CheckConstraint("throughput_ul BETWEEN 0 AND 10000", name="throughput_ul_range"),
        CheckConstraint("latency_ms BETWEEN 0 AND 10000", name="latency_ms_range"),
        CheckConstraint("packet_loss BETWEEN 0 AND 100", name="packet_loss_range"),
        CheckConstraint("prb_utilization BETWEEN 0 AND 100", name="prb_utilization_range"),
        CheckConstraint("active_connections BETWEEN 0 AND 2147483647", name="active_connections_range"),
        CheckConstraint("handover_success_rate BETWEEN 0 AND 100", name="handover_success_rate_range"),
        CheckConstraint("availability BETWEEN 0 AND 100", name="availability_range"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    cell_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cells.id", ondelete="RESTRICT"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[MetricSource] = mapped_column(string_enum(MetricSource, "source"))
    schema_version: Mapped[str] = mapped_column(String(10))
    simulation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("simulation_runs.id", ondelete="RESTRICT")
    )
    ingestion_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ingestion_batches.id", ondelete="RESTRICT")
    )

    rsrp: Mapped[float | None]
    sinr: Mapped[float | None]
    throughput_dl: Mapped[float | None]
    throughput_ul: Mapped[float | None]
    latency_ms: Mapped[float | None]
    packet_loss: Mapped[float | None]
    prb_utilization: Mapped[float | None]
    active_connections: Mapped[int | None]
    handover_success_rate: Mapped[float | None]
    availability: Mapped[float]
