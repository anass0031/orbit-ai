"""Star schema seen by the analysts: which joins a Gold table offers, and whether what they read is still fresh."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.models import Dataset
from app.services.gold_views import label_column
from app.services.runs import aware


def joins_of(db: Session, ds: Dataset) -> list[dict]:
    """Joins declared on a fact: foreign key → dimension key, with the SQL to use."""
    out = []
    for rel in ds.relationships or []:
        dim = db.scalar(select(Dataset).where(Dataset.layer == "gold", Dataset.name == rel.get("dimension")))
        if dim is None or not dim.primary_key:
            continue
        key, column = dim.primary_key[0], rel["column"]
        out.append({"column": column, "dimension": dim.qualified_name, "key": key,
                    "label": rel.get("label") or label_column(dim.schema or [], key, dim.name),
                    "sql": f"JOIN {dim.qualified_name} ON {ds.name}.{column} = {dim.name}.{key}"})
    return out


def stale_datasets(db: Session, names: list[str]) -> list[dict]:
    """Datasets read by a query that are older than ORBIT_STALE_AFTER_HOURS."""
    hours = get_settings().stale_after_hours
    now, out = utcnow(), []
    for qualified in sorted(set(names or [])):
        layer, _, name = qualified.partition(".")
        ds = db.scalar(select(Dataset).where(Dataset.layer == layer, Dataset.name == name))
        if ds is None or ds.last_updated_at is None:
            continue
        age = now - aware(ds.last_updated_at)
        if age > timedelta(hours=hours):
            out.append({"dataset": qualified, "last_updated_at": aware(ds.last_updated_at), "age_hours": round(age.total_seconds() / 3600, 1), "limit_hours": hours})
    return out
