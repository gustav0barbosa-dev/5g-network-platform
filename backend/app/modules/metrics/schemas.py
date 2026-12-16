import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.modules.metrics.contracts import MetricSource


class MetricRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: uuid.UUID
    cell_id: uuid.UUID
    timestamp: datetime
    source: MetricSource
    schema_version: str
    simulation_run_id: uuid.UUID | None
    ingestion_batch_id: uuid.UUID | None

    rsrp: float | None
    sinr: float | None
    throughput_dl: float | None
    throughput_ul: float | None
    latency_ms: float | None
    packet_loss: float | None
    prb_utilization: float | None
    active_connections: int | None
    handover_success_rate: float | None
    availability: float
