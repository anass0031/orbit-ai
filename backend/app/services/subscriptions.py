"""Scheduled reports and data alerts created by analysts.

- Report: on a schedule, run a saved query (or every widget of a dashboard) with the owner's rights and e-mail the
  result (table and / or CSV) + in-app notification.
- Alert: on a schedule, run a saved query and test a condition on the result (e.g. revenue < 10,000, rows > 0).
  The owner is notified when the condition BECOMES true (once, not at every check) and again when it recovers.

Schedules use the same format as the pipeline schedules (interval / daily / weekly / monthly / cron, UTC) and are
processed by the same scheduler tick (every 60 s).
"""
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.errors import Forbidden, NotFound, OrbitError, ValidationFailed
from app.core.logging import log_event
from app.db.base import utcnow
from app.models import Dashboard, SQLQuery, Subscription, User
from app.services import automation, notify
from app.services.audit import audit
from app.services.runs import aware
from app.services.sql_assist import bind
from app.services.sql_engine import analyze, execute

logger = logging.getLogger("orbit.subscriptions")
OPS = (">", ">=", "<", "<=", "=", "!=", "rows>0", "rows=0", "changed")
AGGS = ("first", "min", "max", "sum", "avg", "count")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
REPORT_ROWS = 5000
MAX_HISTORY = 30


def get(db: Session, user: User, sub_id: str) -> Subscription:
    s = db.get(Subscription, sub_id)
    if s is None or (s.owner_id != user.id and user.role != "admin"):
        raise NotFound("Report or alert not found")
    return s


def _schedule(sched: dict) -> dict:
    sched = {**automation.DEFAULTS["schedule"], **(sched or {}), "enabled": True}
    try:
        _check_schedule(sched)
    except ValueError as exc:
        raise ValidationFailed(str(exc), details=[{"field": "schedule", "message": str(exc)}]) from exc
    return sched


def _check_schedule(s: dict) -> None:
    if s["kind"] not in automation.SCHEDULE_KINDS:
        raise ValueError("Schedule kind must be interval, daily, weekly, monthly or cron")
    if s["kind"] == "interval" and not 5 <= int(s.get("every_minutes") or 0) <= 60 * 24 * 31:
        raise ValueError("Every N minutes: at least 5")
    if s["kind"] in ("daily", "weekly", "monthly") and not automation.TIME_RE.match(s.get("time") or ""):
        raise ValueError("Time must be HH:MM (UTC)")
    if s["kind"] == "weekly" and not s.get("weekdays"):
        raise ValueError("Choose at least one day")
    if s["kind"] == "cron":
        automation.parse_cron(s.get("cron") or "")


def _validate(db: Session, user: User, body: dict, current: Subscription | None = None) -> dict:
    kind = body.get("kind", current.kind if current else None)
    if kind not in ("report", "alert"):
        raise ValidationFailed("Kind must be report or alert", details=[{"field": "kind", "message": "report | alert"}])
    title = (body.get("title", current.title if current else "") or "").strip()
    if not title:
        raise ValidationFailed("Give a title", details=[{"field": "title", "message": "required"}])
    qid = body.get("saved_query_id", current.saved_query_id if current else None)
    did = body.get("dashboard_id", current.dashboard_id if current else None)
    if kind == "alert" and not qid:
        raise ValidationFailed("An alert watches a saved query", details=[{"field": "saved_query_id", "message": "required"}])
    if bool(qid) == bool(did):
        raise ValidationFailed("Choose a saved query or a dashboard", details=[{"field": "saved_query_id", "message": "one of the two"}])
    params = body.get("params", current.params if current else {}) or {}
    if qid:
        q = db.get(SQLQuery, qid)
        if q is None or not q.is_saved:
            raise ValidationFailed("Unknown saved query", details=[{"field": "saved_query_id", "message": "unknown"}])
        try:
            analyze(db, user.role, bind(q.sql, params, validation=True))
        except OrbitError as exc:
            raise ValidationFailed(f"The saved query cannot run for you: {exc.message}", details=[{"field": "saved_query_id", "message": exc.message}]) from exc
    if did and db.get(Dashboard, did) is None:
        raise ValidationFailed("Unknown dashboard", details=[{"field": "dashboard_id", "message": "unknown"}])
    cond = body.get("condition", current.condition if current else None)
    if kind == "alert":
        cond = dict(cond or {})
        if cond.get("op") not in OPS:
            raise ValidationFailed(f"Condition: one of {', '.join(OPS)}", details=[{"field": "condition.op", "message": "unknown operator"}])
        if cond["op"] in (">", ">=", "<", "<=", "=", "!=", "changed"):
            if not cond.get("column"):
                raise ValidationFailed("Condition: choose the column", details=[{"field": "condition.column", "message": "required"}])
            if (cond.get("aggregate") or "first") not in AGGS:
                raise ValidationFailed(f"Condition: aggregate one of {', '.join(AGGS)}", details=[{"field": "condition.aggregate", "message": "unknown"}])
            if cond["op"] != "changed":
                try:
                    cond["value"] = float(cond.get("value"))
                except (TypeError, ValueError) as exc:
                    raise ValidationFailed("Condition: give a number to compare with", details=[{"field": "condition.value", "message": "number"}]) from exc
    ch = dict(body.get("channels", current.channels if current else {}) or {})
    ch["emails"] = [e.strip() for e in (ch.get("emails") if isinstance(ch.get("emails"), list) else str(ch.get("emails") or "").split(","))
                    if e.strip()]
    bad = [e for e in ch["emails"] if not EMAIL_RE.match(e)]
    if bad:
        raise ValidationFailed(f"Invalid e-mail address: {bad[0]}", details=[{"field": "channels.emails", "message": "invalid"}])
    ch.setdefault("in_app", True)
    if ch.get("format", "table") not in ("table", "csv", "both"):
        raise ValidationFailed("Format: table, csv or both", details=[{"field": "channels.format", "message": "unknown"}])
    if kind == "report" and not ch["emails"] and not ch["in_app"]:
        raise ValidationFailed("A report needs at least one channel (e-mail or in-app)", details=[{"field": "channels", "message": "required"}])
    return {"kind": kind, "title": title[:160], "saved_query_id": qid or None, "dashboard_id": did or None, "params": params,
            "condition": cond if kind == "alert" else None, "channels": ch,
            "schedule": _schedule(body.get("schedule", current.schedule if current else {})),
            "enabled": bool(body.get("enabled", current.enabled if current else True))}


def create(db: Session, user: User, body: dict) -> Subscription:
    v = _validate(db, user, body)
    s = Subscription(owner_id=user.id, **v, next_run_at=automation.next_run(v["schedule"], utcnow()) if v["enabled"] else None, history=[])
    db.add(s)
    db.flush()
    audit(db, actor=user, action=f"{v['kind']}.create", resource_type="subscription", resource_id=s.id, details={"title": s.title})
    return s


def update(db: Session, user: User, s: Subscription, body: dict) -> Subscription:
    v = _validate(db, user, body, s)
    for k, val in v.items():
        setattr(s, k, val)
    s.next_run_at = automation.next_run(s.schedule, utcnow()) if s.enabled else None
    if "condition" in body:
        s.triggered = False
    audit(db, actor=user, action=f"{s.kind}.update", resource_type="subscription", resource_id=s.id, details={"title": s.title})
    return s


def delete(db: Session, user: User, s: Subscription) -> None:
    audit(db, actor=user, action=f"{s.kind}.delete", resource_type="subscription", resource_id=s.id, details={"title": s.title})
    db.delete(s)


def out(db: Session, s: Subscription) -> dict:
    q = db.get(SQLQuery, s.saved_query_id) if s.saved_query_id else None
    d = db.get(Dashboard, s.dashboard_id) if s.dashboard_id else None
    return {"id": s.id, "kind": s.kind, "title": s.title, "owner_id": s.owner_id, "saved_query_id": s.saved_query_id,
            "saved_query": q.title if q else None, "dashboard_id": s.dashboard_id, "dashboard": d.title if d else None,
            "schedule": s.schedule, "schedule_text": automation.describe(s.schedule), "params": s.params or {}, "condition": s.condition,
            "channels": s.channels, "enabled": s.enabled, "next_run_at": s.next_run_at, "last_run_at": s.last_run_at,
            "last_status": s.last_status, "last_value": s.last_value, "triggered": s.triggered,
            "history": list(reversed(s.history or []))[:MAX_HISTORY], "created_at": s.created_at}


def listing(db: Session, user: User) -> list[dict]:
    q = select(Subscription) if user.role == "admin" else select(Subscription).where(Subscription.owner_id == user.id)
    return [out(db, s) for s in db.scalars(q.order_by(Subscription.created_at.desc()))]


# ── execution ────────────────────────────────────────────────────────────
def _run_sql(db: Session, owner: User, sql: str, params: dict) -> dict:
    res = execute(db, analyze(db, owner.role, bind(sql, params)), max_rows=REPORT_ROWS)
    return {"columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated}


def _value(res: dict, cond: dict) -> float | None:
    names = [c["name"] for c in res["columns"]]
    if cond["column"] not in names:
        raise ValidationFailed(f"Column '{cond['column']}' is not in the result ({', '.join(names[:8])})")
    i = names.index(cond["column"])
    vals = [r[i] for r in res["rows"] if isinstance(r[i], int | float) and not isinstance(r[i], bool)]
    agg = cond.get("aggregate") or "first"
    if agg == "count":
        return float(len(res["rows"]))
    if not vals:
        return None
    return float({"first": vals[0], "min": min(vals), "max": max(vals), "sum": sum(vals), "avg": sum(vals) / len(vals)}[agg])


def _fmt(v: float | None) -> str:
    if v is None:
        return "no value"
    return f"{v:,.2f}" if abs(v) >= 1000 or v != int(v) else f"{int(v):,}"


def _test(op: str, value: float | None, ref: float) -> bool:
    if value is None:
        return False
    return {">": value > ref, ">=": value >= ref, "<": value < ref, "<=": value <= ref, "=": value == ref, "!=": value != ref}[op]


def _csv(res: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c["name"] for c in res["columns"]])
    w.writerows(res["rows"])
    return buf.getvalue().encode("utf8")


def _deliver(db: Session, s: Subscription, title: str, text: str, level: str, tables: list[tuple[str, dict]]) -> list[dict]:
    from app.services.destinations import _html_table

    ch = s.channels or {}
    out = []
    if ch.get("in_app", True):
        notify.in_app(db, roles=[], extra_user_ids=[s.owner_id], title=title, message=text, level=level, link="/reports")
        out.append({"channel": "in_app", "status": "sent"})
    if ch.get("emails"):
        fmt = ch.get("format", "table")
        html = f"<p>{text}</p>" + "".join(f"<h3>{name}</h3>" + _html_table(r["columns"], r["rows"][:50]) for name, r in tables) \
            if fmt in ("table", "both") and tables else None
        files = [(re.sub(r"[^A-Za-z0-9_-]+", "_", name)[:60] + ".csv", _csv(r), "text/csv") for name, r in tables] if fmt in ("csv", "both") else []
        try:
            notify.send_email(ch["emails"], f"[ORBIT] {title}", text, html, files)
            out.append({"channel": "email", "status": "sent"})
        except notify.DeliveryError as exc:
            out.append({"channel": "email", "status": "failed", "detail": str(exc)})
    return out


def run(db: Session, s: Subscription, now: datetime | None = None) -> dict:
    """Execute one report / alert now. Never raises: the outcome is stored in `history`."""
    now = now or utcnow()
    owner = db.get(User, s.owner_id)
    entry: dict = {"at": now.isoformat(timespec="seconds")}
    try:
        if owner is None or not owner.is_active:
            raise Forbidden("The owner of this report is no longer active")
        if s.kind == "report":
            if s.saved_query_id:
                q = db.get(SQLQuery, s.saved_query_id)
                tables = [(q.title or "query", _run_sql(db, owner, q.sql, s.params or {}))]
            else:
                from app.services import dashboards

                d = db.get(Dashboard, s.dashboard_id)
                data = dashboards.data(db, owner, d, s.params or {})
                tables = [(w["title"], data["widgets"][w["id"]]) for w in d.widgets if not data["widgets"][w["id"]]["error"]]
            rows = sum(r["row_count"] for _, r in tables)
            entry.update(status="sent", value=f"{rows} row(s)",
                         channels=_deliver(db, s, s.title, f"{s.title}: {rows:,} row(s) in {len(tables)} table(s).", "info", tables))
        else:
            q = db.get(SQLQuery, s.saved_query_id)
            res = _run_sql(db, owner, q.sql, s.params or {})
            c = s.condition
            if c["op"] in ("rows>0", "rows=0"):
                value = float(res["row_count"])
                fire = value > 0 if c["op"] == "rows>0" else value == 0
                desc = f"{res['row_count']} row(s)"
            elif c["op"] == "changed":
                value = _value(res, c)
                fire = s.last_value is not None and str(value) != s.last_value
                desc = f"{c.get('aggregate', 'first')}({c['column']}) = {_fmt(value)} (was {s.last_value})"
            else:
                value = _value(res, c)
                fire = _test(c["op"], value, c["value"])
                desc = f"{c.get('aggregate', 'first')}({c['column']}) = {_fmt(value)}" + (f" {c['op']} {_fmt(c['value'])}" if fire else "")
            entry.update(value=str(value), status="triggered" if fire else "ok", detail=desc)
            if fire and (not s.triggered or c["op"] == "changed"):
                entry["channels"] = _deliver(db, s, f"Alert: {s.title}", f"Condition met — {desc}.", "warning", [(q.title or "query", res)])
            elif not fire and s.triggered:
                entry["channels"] = _deliver(db, s, f"Recovered: {s.title}", f"Back to normal — {desc}.", "success", [])
            s.triggered = fire and c["op"] != "changed"
            s.last_value = str(value)[:200]
    except Exception as exc:  # noqa: BLE001 - recorded, and the owner is told
        msg = str(getattr(exc, "message", None) or exc)[:500]
        entry.update(status="failed", detail=msg)
        notify.in_app(db, roles=[], extra_user_ids=[s.owner_id], title=f"{s.title} could not run", message=msg, level="error", link="/reports")
    s.last_run_at, s.last_status = now, entry["status"]
    s.history = [*(s.history or []), entry][-MAX_HISTORY:]
    flag_modified(s, "history")
    return entry


def run_now(db: Session, user: User, s: Subscription) -> dict:
    entry = run(db, s)
    audit(db, actor=user, action=f"{s.kind}.run", resource_type="subscription", resource_id=s.id, details={"status": entry["status"]})
    return entry


def tick(db: Session, now: datetime | None = None) -> int:
    now = aware(now) if now else utcnow()
    n = 0
    due = db.scalars(select(Subscription).where(Subscription.enabled.is_(True), Subscription.next_run_at.is_not(None),
                                                Subscription.next_run_at <= now))
    for s in list(due):
        if aware(s.next_run_at) > now:
            continue
        try:
            s.next_run_at = automation.next_run(s.schedule, now)
            run(db, s, now)
            db.commit()
            n += 1
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log_event(logger, logging.ERROR, "subscription.tick_failed", subscription_id=s.id, error=str(exc))
    return n
