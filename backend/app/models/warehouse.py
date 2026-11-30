"""History of the copies of the Gold star schema into the PostgreSQL warehouse."""
from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, JSONType, utcnow


class WarehousePublication(IdMixin, Base):
    __tablename__ = "warehouse_publications"
    pipeline_id: Mapped[str | None] = mapped_column(String(32), index=True)
    pipeline_name: Mapped[str | None] = mapped_column(String(160))
    run_id: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | succeeded | failed
    tables: Mapped[list] = mapped_column(JSONType, default=list)  # [{table, dataset, version, role, rows, gold_rows, amount, gold_amount}]
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
