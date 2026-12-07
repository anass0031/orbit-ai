"""SQL Studio queries, ML experiments, model registry versions and AI analyst conversations."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, JSONType, RunMixin, TimestampMixin, utcnow

MODEL_STAGES = ("registered", "staging", "production", "archived")


class SQLQuery(IdMixin, TimestampMixin, Base):
    """One row per execution (private history); rows with `is_saved` are named queries shared with everyone."""

    __tablename__ = "sql_queries"
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    title: Mapped[str | None] = mapped_column(String(160))
    sql: Mapped[str] = mapped_column(Text)
    is_saved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    status: Mapped[str] = mapped_column(String(16), default="succeeded")  # succeeded | failed | cancelled | saved
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    row_count: Mapped[int | None] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    datasets: Mapped[list] = mapped_column(JSONType, default=list)  # qualified names read by the query
    source: Mapped[str] = mapped_column(String(16), default="studio")  # studio | export | ai_analyst | pipeline
    # saved queries refreshed by a pipeline: last result snapshot, shown on the dashboard
    last_result: Mapped[dict | None] = mapped_column(JSONType)
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refreshed_by: Mapped[str | None] = mapped_column(String(160))  # pipeline name


class Experiment(IdMixin, RunMixin, Base):
    """One training run: exact dataset version, target, features, split and parameters → metrics + model file."""

    __tablename__ = "experiments"
    name: Mapped[str] = mapped_column(String(160))
    task: Mapped[str] = mapped_column(String(16))  # classification | regression
    model_type: Mapped[str] = mapped_column(String(48))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    dataset_version: Mapped[int] = mapped_column(Integer)
    target: Mapped[str] = mapped_column(String(120))
    features: Mapped[list] = mapped_column(JSONType, default=list)
    split: Mapped[dict] = mapped_column(JSONType, default=dict)  # {strategy, test_size, random_state, …}
    params: Mapped[dict] = mapped_column(JSONType, default=dict)
    metrics: Mapped[dict] = mapped_column(JSONType, default=dict)  # model metrics + baseline metrics
    feature_importance: Mapped[list] = mapped_column(JSONType, default=list)
    artifact_location: Mapped[str | None] = mapped_column(Text)  # object key of the joblib file


class ModelVersion(IdMixin, Base):
    """Model registry: a named model has numbered versions, each pointing to an experiment's artifact."""

    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("name", "version"),)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(16), default="registered")  # registered | staging | production | archived
    artifact_location: Mapped[str] = mapped_column(Text)
    metrics: Mapped[dict] = mapped_column(JSONType, default=dict)
    description: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiConversation(IdMixin, TimestampMixin, Base):
    __tablename__ = "ai_conversations"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))


class AiMessage(IdMixin, Base):
    __tablename__ = "ai_messages"
    conversation_id: Mapped[str] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    # assistant: {kind, interpretation, plan, sql, sql_attempts, columns, rows, chart, datasets, grounding, comparisons, …}
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    feedback: Mapped[dict | None] = mapped_column(JSONType)  # {rating: up|down, comment, at}
