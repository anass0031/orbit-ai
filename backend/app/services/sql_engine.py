"""Read-only SQL over lakehouse datasets (SQL Studio and the AI analyst).

Safety, in layers:
1. Static guard (sqlglot): exactly one SELECT / WITH … SELECT / set operation; no table functions (read_csv,
   read_parquet, …) or file / system functions; every table is `layer.dataset` (or a CTE) that the user's role may read.
2. Runtime sandbox (DuckDB): only the referenced datasets are loaded (from MinIO), then external access is disabled
   and the configuration locked before the user's SQL runs — even a guard bypass cannot read files or change settings.
3. Limits: rows returned (`ORBIT_SQL_MAX_ROWS`, truncation reported), wall-clock timeout (`ORBIT_SQL_TIMEOUT_S`,
   enforced with `duckdb.interrupt()`), memory limit, and cancellation by run id.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

import duckdb
import sqlglot
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlglot import exp

from app.core.config import get_settings
from app.core.errors import OrbitError, ValidationFailed
from app.core.permissions import can_read_dataset
from app.core.serialize import jsonable
from app.ingestion.schema import arrow_type_name
from app.lakehouse import catalog
from app.models import Dataset

LAYERS = ("bronze", "silver", "gold")
MAX_SQL_CHARS = 20000
EXPORT_MAX_ROWS = 100_000
# Functions that touch files, the network, the environment or the engine itself. External access is also disabled
# at runtime; this list gives a clear message instead of a DuckDB permission error.
BLOCKED_FUNCTIONS = re.compile(
    r"^(read_\w+|.*_scan|glob|getenv|current_setting|duckdb_\w+|pragma_\w+|load|install|attach|detach|"
    r"sniff_csv|parquet_\w+|query|query_table|iceberg_\w+|delta_\w+|http\w*|which_secret)$", re.I)


class SqlError(OrbitError):
    """A query accepted by the guard that failed in the engine (unknown column, type error…)."""

    status_code = 422
    code = "sql_error"


class SqlTimeout(OrbitError):
    status_code = 408
    code = "sql_timeout"


class SqlCancelled(OrbitError):
    status_code = 409
    code = "sql_cancelled"


@dataclass
class Plan:
    sql: str  # the statement without trailing semicolons
    datasets: list[Dataset]  # referenced datasets, in first-use order
    statement_type: str


@dataclass
class QueryResult:
    columns: list[dict]
    rows: list[list]
    row_count: int
    truncated: bool
    duration_ms: int
    load_ms: int
    datasets: list[str] = field(default_factory=list)


def _first_line(exc: Exception) -> str:
    return str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__


def readable(db: Session, role: str) -> dict[str, Dataset]:
    """Datasets (with data) the role may read, by qualified name."""
    return {d.qualified_name: d for d in db.scalars(select(Dataset).where(Dataset.current_version > 0)) if can_read_dataset(role, d)}


# ── static guard ──────────────────────────────────────────────────────────
def analyze(db: Session, role: str, sql: str) -> Plan:
    text = (sql or "").strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    if not text:
        raise ValidationFailed("Write a SELECT query first", details=[{"field": "sql", "message": "empty query"}])
    if len(text) > MAX_SQL_CHARS:
        raise ValidationFailed(f"The query is longer than {MAX_SQL_CHARS:,} characters")
    try:
        stmts = [s for s in sqlglot.parse(text, read="duckdb") if s is not None]
    except sqlglot.errors.ParseError as exc:
        raise ValidationFailed(f"SQL syntax error: {_first_line(exc)}", details=[{"field": "sql", "message": "syntax error"}]) from exc
    if len(stmts) != 1:
        raise ValidationFailed("Run one statement at a time (found several separated by ';')")
    stmt = stmts[0]
    if not isinstance(stmt, exp.Select | exp.Union | exp.Except | exp.Intersect):
        kind = stmt.key.upper() if stmt.key else type(stmt).__name__
        raise ValidationFailed(f"SQL Studio is read-only: only SELECT queries are allowed (got {kind})",
                               details=[{"field": "sql", "message": "not a SELECT"}])
    for node in stmt.walk():
        if isinstance(node, exp.Insert | exp.Update | exp.Delete | exp.Create | exp.Drop | exp.Alter | exp.Command
                      | exp.Pragma | exp.Set | exp.Copy):
            raise ValidationFailed("SQL Studio is read-only: data-changing or engine commands are not allowed")
        if isinstance(node, exp.Func):
            name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
            if name and BLOCKED_FUNCTIONS.match(name):
                raise ValidationFailed(f"Function {name.lower()}() is not allowed: query datasets by name, e.g. gold.revenue_by_region")

    ctes = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
    allowed = readable(db, role)
    used: dict[str, Dataset] = {}
    for t in stmt.find_all(exp.Table):
        name, schema, cat = t.name, t.db, t.catalog
        if not name or isinstance(t.this, exp.Func):
            raise ValidationFailed("Table functions are not allowed in FROM; query datasets by name, e.g. silver.orders_clean")
        if cat:
            raise ValidationFailed(f"Use layer.dataset names (e.g. gold.{name}), not catalog-qualified '{t.sql()}'")
        if not schema:
            if name.lower() in ctes:
                continue
            hint = [q for q in allowed if q.split(".", 1)[1] == name.lower()]
            raise ValidationFailed(f"Qualify '{name}' with its layer" + (f", e.g. {hint[0]}" if hint else " (bronze, silver or gold)"),
                                   details=[{"field": "sql", "message": f"unqualified table {name}"}])
        qn = f"{schema.lower()}.{name.lower()}"
        if schema.lower() not in LAYERS or qn not in allowed:
            # same message whether it does not exist or the role cannot read it: no information leak
            raise ValidationFailed(f"Dataset {qn} does not exist or your role cannot read it",
                                   details=[{"field": "sql", "message": f"unknown dataset {qn}"}])
        used.setdefault(qn, allowed[qn])
    return Plan(sql=text, datasets=list(used.values()), statement_type=stmt.key.upper())


# ── execution ─────────────────────────────────────────────────────────────
_running: dict[str, tuple[duckdb.DuckDBPyConnection, str | None]] = {}  # run id → (connection, owner)
_cancelled: set[str] = set()
_lock = threading.Lock()


def cancel(run_id: str, user_id: str | None = None) -> bool:
    """Interrupt a running query started with this run id by this user. True if one was running."""
    with _lock:
        entry = _running.get(run_id)
        if entry is None or (user_id is not None and entry[1] != user_id):
            return False  # unknown, finished, or someone else's query: same answer
        _cancelled.add(run_id)
    entry[0].interrupt()
    return True





def execute(db: Session, plan: Plan, *, max_rows: int | None = None, timeout_s: float | None = None,
            run_id: str | None = None, user_id: str | None = None) -> QueryResult:
    s = get_settings()
    max_rows = max_rows or s.sql_max_rows
    timeout_s = timeout_s or s.sql_timeout_s
    con = duckdb.connect()
    t0 = time.perf_counter()
    try:
        con.execute("SET threads = 4")
        con.execute("SET memory_limit = '1GB'")
        for ds in plan.datasets:  # current version of each referenced dataset, read from object storage
            table = catalog.read_table(catalog.get_version(db, ds, None))
            con.register("__src", table)
            con.execute(f"CREATE SCHEMA IF NOT EXISTS {ds.layer}")
            con.execute(f'CREATE TABLE {ds.layer}."{ds.name}" AS SELECT * FROM __src')
            con.unregister("__src")
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        load_ms = int((time.perf_counter() - t0) * 1000)

        if run_id:
            with _lock:
                _running[run_id] = (con, user_id)
        timed_out = threading.Event()

        def on_timeout() -> None:
            timed_out.set()
            con.interrupt()

        timer = threading.Timer(timeout_s, on_timeout)
        q0 = time.perf_counter()
        timer.start()
        try:
            reader = con.execute(plan.sql).fetch_record_batch(2048)
            cols = [{"name": f.name, "type": arrow_type_name(f.type), "db_type": str(f.type)} for f in reader.schema]
            rows: list = []
            for batch in reader:  # stop reading once the result is known to be truncated
                rows.extend(zip(*(c.to_pylist() for c in batch.columns), strict=False))
                if len(rows) > max_rows:
                    break
        except duckdb.InterruptException as exc:
            if run_id and run_id in _cancelled:
                raise SqlCancelled("Stopped at your request before it finished; nothing was returned") from exc
            if timed_out.is_set():
                raise SqlTimeout(f"The query exceeded the {timeout_s:g} s time limit and was stopped") from exc
            raise SqlError("The query was interrupted") from exc
        except duckdb.Error as exc:
            raise SqlError(_first_line(exc).replace("Binder Error: ", "").replace("Catalog Error: ", "")) from exc
        finally:
            timer.cancel()
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        return QueryResult(columns=cols, rows=[[jsonable(v) for v in r] for r in rows], row_count=len(rows), truncated=truncated,
                           duration_ms=int((time.perf_counter() - q0) * 1000), load_ms=load_ms,
                           datasets=[d.qualified_name for d in plan.datasets])
    finally:
        if run_id:
            with _lock:
                _running.pop(run_id, None)
                _cancelled.discard(run_id)
        con.close()
