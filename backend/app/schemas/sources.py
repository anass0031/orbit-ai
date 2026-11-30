from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.identity import ORM

ConnectorType = Literal["postgres", "mysql", "rest_api", "kafka"]
JobMode = Literal["full", "incremental", "scheduled", "streaming"]


class SourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    connector_type: ConnectorType
    config: dict = Field(default_factory=dict)
    description: str | None = Field(default=None, max_length=2000)


class SourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    config: dict | None = None
    description: str | None = Field(default=None, max_length=2000)


class SourceObjectOut(ORM):
    id: str
    source_id: str
    name: str
    object_type: str
    schema_: list[dict] = Field(alias="schema", serialization_alias="schema")
    schema_history: list[dict]
    sample_rows: list[dict]
    warnings: list[str]
    row_estimate: int | None = None
    inferred_primary_key: list[str]
    inferred_timestamp_columns: list[str]
    profile: list[dict]
    discovered_at: datetime | None = None


class JobCreate(BaseModel):
    source_id: str
    source_object_id: str | None = None
    name: str | None = Field(default=None, max_length=160)
    mode: JobMode = "full"
    destination_name: str | None = Field(default=None, max_length=63)
    watermark_column: str | None = Field(default=None, max_length=120)
    schedule_interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    batch_interval_seconds: int | None = Field(default=None, ge=5, le=3600)
    max_batch_messages: int | None = Field(default=None, ge=1, le=50000)
    run_now: bool = True


class JobUpdate(BaseModel):
    schedule_interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    batch_interval_seconds: int | None = Field(default=None, ge=5, le=3600)
    max_batch_messages: int | None = Field(default=None, ge=1, le=50000)


class JobOut(ORM):
    id: str
    source_id: str
    source_object_id: str | None = None
    name: str
    mode: str
    schedule_interval_minutes: int | None = None
    destination_name: str
    destination_dataset_id: str | None = None
    watermark_column: str | None = None
    watermark_value: str | None = None
    status: str
    config: dict
    owner_id: str | None = None
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_at: datetime


class IngestionRunOut(ORM):
    id: str
    job_id: str
    trigger: str
    status: str
    queued_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    records_in: int | None = None
    records_out: int | None = None
    records_quarantined: int | None = None
    error_class: str | None = None
    error_message: str | None = None
    retryable: bool = False
    attempt: int = 1
    retry_of_id: str | None = None
    watermark_from: str | None = None
    watermark_to: str | None = None
    dataset_version_id: str | None = None
    job_name: str | None = None
    job_mode: str | None = None
    source_name: str | None = None
    destination: str | None = None


class IngestionRunDetail(IngestionRunOut):
    quarantine_location: str | None = None
    correlation_id: str | None = None
    cancel_requested: bool = False
    logs: list[dict]


class TopicCreate(BaseModel):
    name: str = Field(max_length=249)
    partitions: int = 3
    retention_hours: int = 168


class ProducerStart(BaseModel):
    topic: str = "orbit.demo.order_events"
    events_per_second: int = 20
    duration_seconds: int = 300
    malformed_ratio: float = 0.02
