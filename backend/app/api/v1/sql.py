"""SQL Studio: read-only queries over datasets, private history, shared saved queries, CSV export."""
import re

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.config import get_settings
from app.db.session import get_db
from app.models import User
from app.services import sql_studio as svc
from app.services.sql_engine import EXPORT_MAX_ROWS, MAX_SQL_CHARS, analyze, cancel

router = APIRouter(prefix="/sql", tags=["sql studio"])
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


class SqlBody(BaseModel):
    sql: str = Field(max_length=MAX_SQL_CHARS + 100)
    params: dict = Field(default_factory=dict)  # values of the {{parameters}}
    # client-generated id so the browser tab can cancel its own running query
    run_id: str | None = Field(default=None, pattern=RUN_ID.pattern)


class SavedCreate(BaseModel):
    title: str = Field(max_length=160)
    sql: str = Field(max_length=MAX_SQL_CHARS + 100)


class SavedUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    sql: str | None = Field(default=None, max_length=MAX_SQL_CHARS + 100)


@router.get("/info", summary="Engine and limits")
def info(_: User = Depends(require("sql.run"))):
    s = get_settings()
    return {"engine": "DuckDB", "read_only": True, "max_rows": s.sql_max_rows, "timeout_s": s.sql_timeout_s,
            "export_max_rows": EXPORT_MAX_ROWS}


@router.get("/schema", summary="Datasets the user can query, with their columns")
def schema(db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    return svc.schema_tree(db, user)


@router.post("/execute", summary="Run one read-only SELECT")
def execute(body: SqlBody, db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    return svc.run_query(db, user, body.sql, run_id=body.run_id, params=body.params)


@router.post("/validate", summary="Check a query without running it: datasets read, or the reason it is refused")
def validate(body: SqlBody, db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    from app.services.sql_assist import bind, placeholders

    plan = analyze(db, user.role, bind(body.sql, body.params, validation=True))
    return {"valid": True, "statement_type": plan.statement_type, "datasets": [d.qualified_name for d in plan.datasets],
            "params": placeholders(body.sql)}


@router.post("/runs/{run_id}/cancel", summary="Stop one of your running queries")
def cancel_run(run_id: str, user: User = Depends(require("sql.run"))):
    return {"cancelled": cancel(run_id, user.id)}


@router.post("/export", summary="Run the query and download the result as CSV (up to 100,000 rows)")
def export(body: SqlBody, db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    text, rows, truncated = svc.export_csv(db, user, body.sql, body.params)
    return Response(content=text, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="orbit-query.csv"',
        "X-Orbit-Rows": str(rows), "X-Orbit-Truncated": "true" if truncated else "false"})


@router.get("/history", summary="Your own query history, newest first")
def history(status: str | None = None, q: str | None = None, limit: int = Query(30, ge=1, le=200), offset: int = Query(0, ge=0),
            db: Session = Depends(get_db), user: User = Depends(require("sql.run"))):
    return svc.history(db, user, status=status, q=q, limit=limit, offset=offset)


@router.get("/saved", summary="Saved queries (shared with every user)")
def saved(db: Session = Depends(get_db), _: User = Depends(require("sql.run"))):
    return svc.list_saved(db)


@router.post("/saved", status_code=201)
def create_saved(body: SavedCreate, db: Session = Depends(get_db), user: User = Depends(require("sql.save"))):
    q = svc.save(db, user, title=body.title, sql=body.sql)
    db.commit()
    return svc.query_out(q, user.full_name)


@router.patch("/saved/{query_id}")
def update_saved(query_id: str, body: SavedUpdate, db: Session = Depends(get_db), user: User = Depends(require("sql.save"))):
    q = svc.update(db, user, svc.get_saved(db, query_id), title=body.title, sql=body.sql)
    db.commit()
    return svc.query_out(q)


@router.delete("/saved/{query_id}", status_code=204)
def delete_saved(query_id: str, db: Session = Depends(get_db), user: User = Depends(require("sql.save"))):
    svc.delete(db, user, svc.get_saved(db, query_id))
    db.commit()


# ── analyst helpers ──
class AskSql(BaseModel):
    question: str = Field(max_length=1000)


class FixSql(BaseModel):
    sql: str = Field(max_length=MAX_SQL_CHARS)
    error: str = Field(default="", max_length=2000)


@router.post("/format", summary="Pretty-print a query (keeps {{parameters}})")
def format_sql(body: SqlBody, _: User = Depends(require("sql.run"))):
    from app.services.sql_assist import format_sql as fmt

    return {"sql": fmt(body.sql)}


@router.post("/ai/generate", summary="Write a read-only query from a question (local AI, schema only)")
def ai_generate(body: AskSql, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    from app.services import sql_assist

    return sql_assist.generate(db, user, body.question)


@router.post("/ai/explain", summary="Explain a query in plain language (local AI)")
def ai_explain(body: SqlBody, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    from app.services import sql_assist

    return sql_assist.explain(db, user, body.sql)


@router.post("/ai/fix", summary="Propose a corrected query for an error (local AI, checked by the read-only guard)")
def ai_fix(body: FixSql, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    from app.services import sql_assist

    return sql_assist.fix(db, user, body.sql, body.error)

