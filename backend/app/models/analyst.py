"""Analyst workspace: dashboards, business glossary, scheduled reports & data alerts, favourites."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, JSONType, TimestampMixin, utcnow


class Dashboard(IdMixin, TimestampMixin, Base):
    """A page of widgets (KPI, charts, tables) fed by read-only queries; shared with every user, edited by its owner."""

    __tablename__ = "dashboards"
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # [{id, title, type, source: {saved_query_id | sql}, x, y: [..], width: 1-12, height: sm|md|lg, options}]
    widgets: Mapped[list] = mapped_column(JSONType, default=list)
    # dashboard filters = parameters used as {{name}} in the widget queries: [{name, type, default, label}]
    filters: Mapped[list] = mapped_column(JSONType, default=list)
    refresh_minutes: Mapped[int | None] = mapped_column(Integer)
    shared: Mapped[bool] = mapped_column(Boolean, default=True)


class GlossaryTerm(IdMixin, TimestampMixin, Base):
    """Business vocabulary ("Active customer", "Net revenue") linked to datasets / columns; used by the AI analyst."""

    __tablename__ = "glossary_terms"
    name: Mapped[str] = mapped_column(String(120), unique=True)
    definition: Mapped[str] = mapped_column(Text)
    synonyms: Mapped[list] = mapped_column(JSONType, default=list)
    # [{"dataset": "gold.revenue_by_month", "column": "revenue"}]
    links: Mapped[list] = mapped_column(JSONType, default=list)
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Subscription(IdMixin, TimestampMixin, Base):
    """Scheduled report (e-mail a saved query / dashboard) or data alert (notify when a condition becomes true)."""

    __tablename__ = "subscriptions"
    kind: Mapped[str] = mapped_column(String(16))  # report | alert
    title: Mapped[str] = mapped_column(String(160))
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    saved_query_id: Mapped[str | None] = mapped_column(ForeignKey("sql_queries.id", ondelete="CASCADE"))
    dashboard_id: Mapped[str | None] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"))
    schedule: Mapped[dict] = mapped_column(JSONType, default=dict)  # same format as the pipeline schedules
    params: Mapped[dict] = mapped_column(JSONType, default=dict)  # values of {{parameters}}
    # alert: {"column": "revenue", "op": "<", "value": 1000, "aggregate": "first|min|max|sum|count"} or {"op": "rows>0"}
    condition: Mapped[dict | None] = mapped_column(JSONType)
    channels: Mapped[dict] = mapped_column(JSONType, default=dict)  # {in_app: bool, emails: [...], format: table|csv|both}
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(16))  # sent | triggered | ok | failed
    last_value: Mapped[str | None] = mapped_column(String(200))
    triggered: Mapped[bool] = mapped_column(Boolean, default=False)  # alert currently firing (notify once until it recovers)
    history: Mapped[list] = mapped_column(JSONType, default=list)  # last 30 executions


class Favorite(IdMixin, Base):
    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("user_id", "kind", "ref_id"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # query | dashboard | dataset
    ref_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
