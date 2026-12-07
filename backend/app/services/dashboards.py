"""Analyst dashboards: widgets (KPI, charts, tables) fed by read-only queries, dashboard filters, sharing.

Each widget is computed with the rights of the person who LOOKS at the dashboard (same read-only engine and dataset
access rules as SQL Studio): a widget over a dataset the viewer may not read shows an error, never the data.
Filters are dashboard parameters used as {{name}} in the widget queries (typed literals, never raw SQL).
"""
from __future__ import annotations

import re

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.errors import Conflict, Forbidden, NotFound, OrbitError, ValidationFailed
from app.db.base import new_id
from app.models import Dashboard, SQLQuery, User
from app.processing import params as P
from app.services.audit import audit
from app.services.sql_assist import bind
from app.services.sql_engine import analyze, execute
from app.services.star_model import stale_datasets

WIDGET_TYPES = ("kpi", "bar", "bar_stacked", "bar_horizontal", "line", "area", "area_stacked", "pie", "donut", "scatter", "heatmap", "pivot", "table")
HEIGHTS = ("sm", "md", "lg")
MAX_WIDGETS = 30
WIDGET_ROWS = 1000


def get(db: Session, user: User, dashboard_id: str) -> Dashboard:
    d = db.get(Dashboard, dashboard_id)
    if d is None or (not d.shared and d.owner_id != user.id and user.role != "admin"):
        raise NotFound("Dashboard not found")
    return d


def _own(user: User, d: Dashboard) -> None:
    if d.owner_id != user.id and user.role != "admin":
        raise Forbidden("Only the author or an administrator can change this dashboard")


def _filters(defs: list[dict]) -> list[dict]:
    out = P.validate_definitions([{k: f.get(k) for k in ("name", "type", "default", "description")} for f in defs or []])
    for o, f in zip(out, defs or [], strict=True):
        o["label"] = (f.get("label") or o["name"]).strip()[:60]
    return out


def _source_sql(db: Session, w: dict) -> str:
    src = w.get("source") or {}
    if src.get("saved_query_id"):
        q = db.get(SQLQuery, src["saved_query_id"])
        if q is None or not q.is_saved:
            raise ValidationFailed("The saved query of this widget no longer exists")
        return q.sql
    return str(src.get("sql") or "")


def _widgets(db: Session, user: User, widgets: list[dict], filters: list[dict]) -> list[dict]:
    if len(widgets or []) > MAX_WIDGETS:
        raise ValidationFailed(f"At most {MAX_WIDGETS} widgets per dashboard")
    names = {f["name"] for f in filters} | {"run_date", "start_date", "end_date"}
    out = []
    for i, w in enumerate(widgets or []):
        field = f"widgets.{i}"
        t = w.get("type")
        if t not in WIDGET_TYPES:
            raise ValidationFailed(f"Widget {i + 1}: type must be one of {', '.join(WIDGET_TYPES)}", details=[{"field": f"{field}.type", "message": "unknown"}])
        src = w.get("source") or {}
        if not src.get("saved_query_id") and not (src.get("sql") or "").strip():
            raise ValidationFailed(f"Widget {i + 1}: choose a saved query or write SQL", details=[{"field": f"{field}.source", "message": "required"}])
        sql = _source_sql(db, w)
        unknown = P.used(sql) - names
        if unknown:
            raise ValidationFailed(f"Widget {i + 1}: {{{{{sorted(unknown)[0]}}}}} is not a dashboard filter — add it in Filters",
                                   details=[{"field": f"{field}.source", "message": "unknown parameter"}])
        try:
            analyze(db, user.role, bind(sql, None, validation=True))  # read-only, datasets readable by the author
        except OrbitError as exc:
            raise ValidationFailed(f"Widget {i + 1}: {exc.message}", details=[{"field": f"{field}.source", "message": exc.message}]) from exc
        width = int(w.get("width") or 6)
        if not 2 <= width <= 12:
            raise ValidationFailed(f"Widget {i + 1}: width between 2 and 12 columns", details=[{"field": f"{field}.width", "message": "2–12"}])
        out.append({"id": w.get("id") or new_id()[:10], "title": (w.get("title") or f"Widget {i + 1}").strip()[:120], "type": t,
                    "source": {"saved_query_id": src["saved_query_id"]} if src.get("saved_query_id") else {"sql": src["sql"].strip()},
                    "x": w.get("x") or None, "y": [y for y in (w.get("y") or []) if y][:6], "width": width,
                    "height": w.get("height") if w.get("height") in HEIGHTS else "md", "options": w.get("options") or {}})
    return out


def create(db: Session, user: User, body: dict) -> Dashboard:
    title = (body.get("title") or "").strip()
    if not title:
        raise ValidationFailed("Give the dashboard a title", details=[{"field": "title", "message": "required"}])
    if db.scalar(select(Dashboard).where(func.lower(Dashboard.title) == title.lower())):
        raise Conflict(f"A dashboard named '{title}' already exists", details=[{"field": "title", "message": "already used"}])
    filters = _filters(body.get("filters") or [])
    d = Dashboard(title=title[:160], description=(body.get("description") or None), owner_id=user.id, filters=filters,
                  widgets=_widgets(db, user, body.get("widgets") or [], filters), shared=bool(body.get("shared", True)),
                  refresh_minutes=_refresh(body.get("refresh_minutes")))
    db.add(d)
    db.flush()
    audit(db, actor=user, action="dashboard.create", resource_type="dashboard", resource_id=d.id, details={"title": title})
    return d


def _refresh(v) -> int | None:
    if v in (None, "", 0):
        return None
    v = int(v)
    if not 1 <= v <= 1440:
        raise ValidationFailed("Auto-refresh between 1 and 1,440 minutes", details=[{"field": "refresh_minutes", "message": "1–1440"}])
    return v


def update(db: Session, user: User, d: Dashboard, body: dict) -> Dashboard:
    _own(user, d)
    if "title" in body:
        title = (body["title"] or "").strip()
        if not title:
            raise ValidationFailed("Give the dashboard a title", details=[{"field": "title", "message": "required"}])
        if db.scalar(select(Dashboard).where(func.lower(Dashboard.title) == title.lower(), Dashboard.id != d.id)):
            raise Conflict(f"A dashboard named '{title}' already exists", details=[{"field": "title", "message": "already used"}])
        d.title = title[:160]
    if "description" in body:
        d.description = body["description"] or None
    if "filters" in body:
        d.filters = _filters(body["filters"])
    if "widgets" in body or "filters" in body:
        d.widgets = _widgets(db, user, body.get("widgets", d.widgets), d.filters)
        flag_modified(d, "widgets")
    if "shared" in body:
        d.shared = bool(body["shared"])
    if "refresh_minutes" in body:
        d.refresh_minutes = _refresh(body["refresh_minutes"])
    audit(db, actor=user, action="dashboard.update", resource_type="dashboard", resource_id=d.id, details={"title": d.title})
    return d


def add_widget(db: Session, user: User, d: Dashboard, widget: dict) -> Dashboard:
    return update(db, user, d, {"widgets": [*d.widgets, widget]})


def duplicate(db: Session, user: User, d: Dashboard) -> Dashboard:
    title, n = f"{d.title} (copy)", 2
    while db.scalar(select(Dashboard).where(func.lower(Dashboard.title) == title.lower())):
        title, n = f"{d.title} (copy {n})", n + 1
    return create(db, user, {"title": title, "description": d.description, "filters": d.filters,
                             "widgets": [{**w, "id": None} for w in d.widgets], "shared": False, "refresh_minutes": d.refresh_minutes})


def delete(db: Session, user: User, d: Dashboard) -> None:
    _own(user, d)
    audit(db, actor=user, action="dashboard.delete", resource_type="dashboard", resource_id=d.id, details={"title": d.title})
    db.delete(d)


def listing(db: Session, user: User) -> list[dict]:
    q = select(Dashboard).where(or_(Dashboard.shared.is_(True), Dashboard.owner_id == user.id)).order_by(Dashboard.updated_at.desc())
    owners = {u.id: u.full_name for u in db.scalars(select(User))}
    return [{**out(d), "owner": owners.get(d.owner_id), "widgets": len(d.widgets or [])} for d in db.scalars(q)]


def out(d: Dashboard) -> dict:
    return {"id": d.id, "title": d.title, "description": d.description, "owner_id": d.owner_id, "widgets": d.widgets or [],
            "filters": d.filters or [], "shared": d.shared, "refresh_minutes": d.refresh_minutes, "updated_at": d.updated_at,
            "created_at": d.created_at}


def values_for(d: Dashboard, given: dict | None) -> dict:
    """Filter values: given > filter default; the built-in dates default to today."""
    from datetime import date

    vals = {"run_date": date.today().isoformat(), "start_date": date.today().isoformat(), "end_date": date.today().isoformat()}
    for f in d.filters or []:
        if f.get("default") not in (None, ""):
            vals[f["name"]] = f["default"]
    for k, v in (given or {}).items():
        if v not in (None, ""):
            vals[k] = v
    return vals


def types_of(d: Dashboard) -> dict:
    return {"run_date": "date", "start_date": "date", "end_date": "date", **{f["name"]: f["type"] for f in d.filters or []}}


def widget_data(db: Session, user: User, d: Dashboard, widget: dict, values: dict) -> dict:
    try:
        sql = bind(_source_sql(db, widget), values, types=types_of(d))
        res = execute(db, analyze(db, user.role, sql), max_rows=WIDGET_ROWS)
        return {"columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
                "duration_ms": res.duration_ms + res.load_ms, "datasets": res.datasets, "stale": stale_datasets(db, res.datasets), "error": None}
    except OrbitError as exc:
        return {"columns": [], "rows": [], "row_count": 0, "truncated": False, "stale": [], "error": exc.message}


def data(db: Session, user: User, d: Dashboard, given: dict | None, widget_id: str | None = None) -> dict:
    values = values_for(d, given)
    widgets = [w for w in d.widgets or [] if widget_id is None or w["id"] == widget_id]
    if widget_id and not widgets:
        raise NotFound("Widget not found")
    out = {w["id"]: widget_data(db, user, d, w, values) for w in widgets}
    stale = {s["dataset"]: s for w in out.values() for s in w["stale"]}
    return {"values": values, "widgets": out, "stale": sorted(stale.values(), key=lambda s: s["dataset"])}


SAFE_NAME = re.compile(r"[^A-Za-z0-9_-]+")
