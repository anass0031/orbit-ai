"""SQL Studio: run queries (private history), saved queries (shared), CSV export. Execution is in `sql_engine`."""
from __future__ import annotations

import csv
import io

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, NotFound, OrbitError, ValidationFailed
from app.models import SQLQuery, User
from app.services.audit import audit
from app.services.sql_engine import EXPORT_MAX_ROWS, SqlCancelled, analyze, execute
from app.services.star_model import joins_of, stale_datasets


def run_query(db: Session, user: User, sql: str, *, run_id: str | None = None, source: str = "studio",
              max_rows: int | None = None, params: dict | None = None) -> dict:
    """Guard → execute → history row. Failures are recorded in the history too (then raised).
    {{parameters}} are replaced by typed literals first; the history keeps the SQL that actually ran."""
    from app.services.sql_assist import bind

    sql = bind(sql, params)
    q = SQLQuery(owner_id=user.id, sql=sql, source=source, status="failed", is_saved=False)
    db.add(q)
    try:
        plan = analyze(db, user.role, sql)
        q.datasets = [d.qualified_name for d in plan.datasets]
        res = execute(db, plan, run_id=run_id, max_rows=max_rows, user_id=user.id)
    except SqlCancelled as exc:
        q.status, q.error = "cancelled", exc.message
        db.commit()
        raise
    except OrbitError as exc:
        q.error = exc.message[:4000]
        db.commit()
        raise
    q.status, q.duration_ms, q.row_count, q.truncated = "succeeded", res.duration_ms + res.load_ms, res.row_count, res.truncated
    db.commit()
    return {"query_id": q.id, "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
            "max_rows": max_rows, "duration_ms": res.duration_ms, "load_ms": res.load_ms, "datasets": res.datasets,
            "stale": stale_datasets(db, res.datasets)}


def export_csv(db: Session, user: User, sql: str, params: dict | None = None) -> tuple[str, int, bool]:
    res = run_query(db, user, sql, source="export", max_rows=EXPORT_MAX_ROWS, params=params)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c["name"] for c in res["columns"]])
    w.writerows(res["rows"])
    audit(db, actor=user, action="sql.export", resource_type="sql_query", resource_id=res["query_id"],
          details={"rows": res["row_count"], "truncated": res["truncated"], "datasets": res["datasets"]})
    db.commit()
    return buf.getvalue(), res["row_count"], res["truncated"]


# ── history ───────────────────────────────────────────────────────────────
def query_out(q: SQLQuery, owner: str | None = None) -> dict:
    return {"id": q.id, "title": q.title, "sql": q.sql, "is_saved": q.is_saved, "status": q.status, "source": q.source,
            "duration_ms": q.duration_ms, "row_count": q.row_count, "truncated": q.truncated, "error": q.error,
            "datasets": q.datasets or [], "owner_id": q.owner_id, "owner": owner, "created_at": q.created_at,
            "updated_at": q.updated_at, "refreshed_at": q.refreshed_at, "refreshed_by": q.refreshed_by,
            "last_result": q.last_result if q.is_saved else None, "params": sorted(__import__("app.processing.params", fromlist=["used"]).used(q.sql))}


def history(db: Session, user: User, *, status: str | None, q: str | None, limit: int, offset: int) -> dict:
    stmt = select(SQLQuery).where(SQLQuery.owner_id == user.id, SQLQuery.is_saved.is_(False))
    if status:
        stmt = stmt.where(SQLQuery.status == status)
    if q:
        stmt = stmt.where(func.lower(SQLQuery.sql).contains(q.lower()))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(stmt.order_by(SQLQuery.created_at.desc()).limit(limit).offset(offset)).all()
    return {"items": [query_out(i) for i in items], "total": total, "limit": limit, "offset": offset}


# ── saved queries (shared with every user) ────────────────────────────────
def list_saved(db: Session) -> list[dict]:
    items = db.scalars(select(SQLQuery).where(SQLQuery.is_saved.is_(True)).order_by(SQLQuery.updated_at.desc())).all()
    ids = {i.owner_id for i in items if i.owner_id}
    names = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    return [query_out(i, names.get(i.owner_id)) for i in items]


def get_saved(db: Session, query_id: str) -> SQLQuery:
    q = db.get(SQLQuery, query_id)
    if q is None or not q.is_saved:
        raise NotFound("Saved query not found")
    return q


def _check_title(db: Session, title: str, exclude: str | None = None) -> str:
    title = (title or "").strip()
    if not title:
        raise ValidationFailed("Give the query a name", details=[{"field": "title", "message": "required"}])
    dup = db.scalar(select(SQLQuery).where(SQLQuery.is_saved.is_(True), func.lower(SQLQuery.title) == title.lower()))
    if dup and dup.id != exclude:
        raise Conflict(f"A saved query named '{title}' already exists", details=[{"field": "title", "message": "name already used"}])
    return title


def save(db: Session, user: User, *, title: str, sql: str) -> SQLQuery:
    title = _check_title(db, title)
    from app.services.sql_assist import bind

    plan = analyze(db, user.role, bind(sql, None, validation=True))  # only valid, read-only queries are saved
    text = sql.strip().rstrip(";").strip() if "{{" in sql else plan.sql  # keep the {{parameters}}
    q = SQLQuery(owner_id=user.id, title=title, sql=text, is_saved=True, status="saved", source="studio",
                 datasets=[d.qualified_name for d in plan.datasets])
    db.add(q)
    db.flush()
    audit(db, actor=user, action="sql.save", resource_type="sql_query", resource_id=q.id, details={"title": title})
    return q


def _own(user: User, q: SQLQuery) -> None:
    if q.owner_id != user.id and user.role != "admin":
        raise Forbidden("Only the author (or an administrator) can change this saved query")


def update(db: Session, user: User, q: SQLQuery, *, title: str | None, sql: str | None) -> SQLQuery:
    _own(user, q)
    if title is not None:
        q.title = _check_title(db, title, exclude=q.id)
    if sql is not None:
        from app.services.sql_assist import bind

        plan = analyze(db, user.role, bind(sql, None, validation=True))
        q.sql = sql.strip().rstrip(";").strip() if "{{" in sql else plan.sql
        q.datasets = [d.qualified_name for d in plan.datasets]
    audit(db, actor=user, action="sql.update", resource_type="sql_query", resource_id=q.id)
    return q


def delete(db: Session, user: User, q: SQLQuery) -> None:
    _own(user, q)
    audit(db, actor=user, action="sql.delete", resource_type="sql_query", resource_id=q.id, details={"title": q.title})
    db.delete(q)


def schema_tree(db: Session, user: User) -> list[dict]:
    """Datasets the user can query, with their columns (for the editor's side panel and autocompletion)."""
    from app.services.sql_engine import readable

    return [{"qualified_name": qn, "layer": d.layer, "name": d.name, "rows": d.row_count, "version": d.current_version,
             "model_role": d.model_role, "primary_key": d.primary_key or [], "joins": joins_of(db, d),
             "columns": [{"name": c["name"], "type": c["type"]} for c in (d.schema or [])]}
            for qn, d in sorted(readable(db, user.role).items(), key=lambda x: ({"gold": 0, "silver": 1, "bronze": 2}[x[1].layer], x[0]))]
