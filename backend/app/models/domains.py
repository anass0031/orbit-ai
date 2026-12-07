"""Data domains: business groups ("Sales", "Inventory"…) that keep related Bronze, Silver and Gold datasets together."""
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdMixin, TimestampMixin

DOMAIN_COLORS = ("purple", "cyan", "green", "amber", "red", "blue", "pink", "slate")


class Domain(IdMixin, TimestampMixin, Base):
    __tablename__ = "domains"
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str] = mapped_column(String(16), default="purple")
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
