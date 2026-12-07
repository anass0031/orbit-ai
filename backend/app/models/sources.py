"""Data sources (PostgreSQL, MySQL, REST API, Kafka), their discovered objects, ingestion jobs and runs."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, JSONType, RunMixin, TimestampMixin, utcnow

SOURCE_STATUSES = ("draft", "active", "error", "disabled")
JOB_MODES = ("full", "incremental", "scheduled", "streaming")


class DataSource(IdMixin, TimestampMixin, Base):
    __tablename__ = "data_sources"
    name: Mapped[str] = mapped_column(String(120), unique=True)
    connector_type: Mapped[str] = mapped_column(String(32))  # postgres | mysql | rest_api | kafka
    category: Mapped[str] = mapped_column(String(32))  # databases | apis | streaming
    # draft → active (only after a successful connection test) → disabled ; error when a later test failed
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    description: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSONType, default=dict)  # never contains secrets
    secret_ciphertext: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted JSON {password|credential: …}
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_test_message: Mapped[str | None] = mapped_column(Text)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # PostgreSQL / MySQL: may pipelines write into this database ("Database output")? Off by default.
    write_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # data domain given to the Bronze datasets loaded from this source
    domain_id: Mapped[str | None] = mapped_column(ForeignKey("domains.id", ondelete="SET NULL"))


class SourceObject(IdMixin, TimestampMixin, Base):
    """A table, endpoint or topic discovered inside a source, with its schema."""

    __tablename__ = "source_objects"
    source_id: Mapped[str] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    object_type: Mapped[str] = mapped_column(String(32))  # table | view | endpoint | topic
    schema: Mapped[list] = mapped_column(JSONType, default=list)  # [{name, type, nullable, source_type, primary_key}]
    schema_history: Mapped[list] = mapped_column(JSONType, default=list)  # [{at, changes}]
    sample_rows: Mapped[list] = mapped_column(JSONType, default=list)
    warnings: Mapped[list] = mapped_column(JSONType, default=list)
    row_estimate: Mapped[int | None] = mapped_column(BigInteger)
    inferred_primary_key: Mapped[list] = mapped_column(JSONType, default=list)
    inferred_timestamp_columns: Mapped[list] = mapped_column(JSONType, default=list)  # watermark candidates
    profile: Mapped[list] = mapped_column(JSONType, default=list)
    discovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IngestionJob(IdMixin, TimestampMixin, Base):
    __tablename__ = "ingestion_jobs"
    source_id: Mapped[str] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), index=True)
    source_object_id: Mapped[str | None] = mapped_column(ForeignKey("source_objects.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(160))
    # full: one-off complete load · scheduled: complete load every N minutes
    # incremental: only rows whose watermark column is greater than the last value seen (every N minutes)
    # streaming: Kafka micro-batches every N seconds
    mode: Mapped[str] = mapped_column(String(16), default="full")
    schedule_interval_minutes: Mapped[int | None] = mapped_column(Integer)
    destination_name: Mapped[str] = mapped_column(String(120))  # bronze.<destination_name>
    destination_dataset_id: Mapped[str | None] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"))
    watermark_column: Mapped[str | None] = mapped_column(String(120))
    watermark_value: Mapped[str | None] = mapped_column(String(64))  # incremental: last value · streaming: offsets
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | paused
    config: Mapped[dict] = mapped_column(JSONType, default=dict)  # streaming: consumer group, batch interval…
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class IngestionRun(IdMixin, RunMixin, Base):
    __tablename__ = "ingestion_runs"
    job_id: Mapped[str] = mapped_column(ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")  # manual | schedule | stream | retry
    dataset_version_id: Mapped[str | None] = mapped_column(ForeignKey("dataset_versions.id", ondelete="SET NULL"))
    records_quarantined: Mapped[int | None] = mapped_column(Integer)
    quarantine_location: Mapped[str | None] = mapped_column(Text)
    watermark_from: Mapped[str | None] = mapped_column(String(64))
    watermark_to: Mapped[str | None] = mapped_column(String(64))


class StreamMetric(IdMixin, Base):
    """One sample of a topic's end offset (job_id NULL) or of a streaming job's committed position.

    production rate  = Δ end_offset / Δt between consecutive samples of a topic
    consumption rate = Δ committed_offset / Δt between consecutive samples of a job
    lag              = end_offset − committed position, at sample time
    """

    __tablename__ = "stream_metrics"
    __table_args__ = (Index("ix_stream_metrics_series", "topic", "job_id", "ts"),)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    topic: Mapped[str] = mapped_column(String(255))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), index=True)
    partitions: Mapped[int] = mapped_column(Integer, default=0)
    end_offset: Mapped[int] = mapped_column(BigInteger, default=0)  # Σ partition high watermarks
    retained: Mapped[int | None] = mapped_column(BigInteger)  # Σ (high − low): messages kept by the broker
    committed_offset: Mapped[int | None] = mapped_column(BigInteger)  # Σ committed positions (job samples)
    lag: Mapped[int | None] = mapped_column(BigInteger)
