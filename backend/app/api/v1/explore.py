"""BI explorer: fields of a table (with its dimensions), aggregated queries and filter values — no SQL to write."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.errors import NotFound
from app.core.permissions import can_read_dataset
from app.db.session import get_db
from app.lakehouse import catalog
from app.models import Dataset, User
from app.services import explorer
from app.services.domains import sort_key

router = APIRouter(prefix="/explore", tags=["explore"])


class DimensionIn(BaseModel):
    field: str = Field(max_length=300)
    grain: Literal["day", "week", "month", "quarter", "year"] | None = None


class MeasureIn(BaseModel):
    field: str = Field(max_length=300)
    aggregation: Literal["sum", "avg", "min", "max", "median", "count", "count_distinct"] | None = None
    label: str | None = Field(default=None, max_length=60)


class FilterIn(BaseModel):
    field: str = Field(max_length=300)
    op: Literal["in", "not_in", "eq", "neq", "gt", "gte", "lt", "lte", "between", "contains", "is_null", "not_null"] = "in"
    value: str | float | int | bool | None = None
    values: list[str | float | int | bool | None] | None = Field(default=None, max_length=500)


class SortIn(BaseModel):
    by: str = Field(max_length=200)
    direction: Literal["asc", "desc"] = "desc"


class QueryIn(BaseModel):
    dimensions: list[DimensionIn] = Field(default_factory=list, max_length=3)
    measures: list[MeasureIn] = Field(default_factory=list, max_length=6)
    filters: list[FilterIn] = Field(default_factory=list, max_length=12)
    sort: SortIn | None = None
    limit: int | None = Field(default=None, ge=1, le=5000)


def _readable(db: Session, user: User, dataset_id: str) -> Dataset:
    ds = catalog.get_dataset(db, dataset_id)
    if not can_read_dataset(user.role, ds):
        raise NotFound("Dataset not found")
    return ds


@router.get("/datasets", summary="Tables that can be explored (readable, with data), Gold first, with their domain")
def explorable(db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    items = [d for d in db.scalars(select(Dataset).where(Dataset.current_version > 0)) if can_read_dataset(user.role, d)]
    items.sort(key=lambda d: (0 if d.layer == "gold" else 1, *sort_key(d)))
    return [{"id": d.id, "qualified_name": d.qualified_name, "layer": d.layer, "name": d.name, "model_role": d.model_role,
             "domain_id": d.domain_id, "row_count": d.row_count, "description": d.description} for d in items]


@router.get("/{dataset_id}/fields", summary="Dimensions and measures of a table, including every column of its linked dimensions")
def fields(dataset_id: str, db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    return explorer.fields_out(explorer.model(db, _readable(db, user, dataset_id)))


@router.post("/{dataset_id}/query", summary="Aggregate the table by dimensions and measures, with filters (read-only SQL, same rights as SQL Studio)")
def query(dataset_id: str, body: QueryIn, db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    return explorer.run(db, user, _readable(db, user, dataset_id), body.model_dump(exclude_none=True))


@router.get("/{dataset_id}/values", summary="Distinct values of a field, most frequent first (to build a filter)")
def values(dataset_id: str, field: str = Query(..., max_length=300), q: str | None = Query(None, max_length=200),
           db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    return explorer.values(db, user, _readable(db, user, dataset_id), field, q)
