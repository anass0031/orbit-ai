"""Copy of the Gold star schema into the PostgreSQL warehouse.

One publication = one transaction: dimensions first, then facts, then marts, with real primary keys, foreign keys and
indexes. Each table is reloaded completely, so replaying a publication creates no duplicates. Before the commit the
warehouse is compared with Gold (rows of every table, sum of `amount`): any difference or error cancels everything and
the warehouse keeps its previous state.
"""
from __future__ import annotations

import json

import psycopg
import pyarrow as pa
import pyarrow.compute as pc
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import utcnow
from app.lakehouse import catalog
from app.models import Dataset, DatasetVersion, Pipeline, PipelineRun, WarehousePublication

SCHEMA = "warehouse"
ROLE_ORDER = {"dimension": 0, "fact": 1, "mart": 2}
AMOUNT = "amount"


class WarehouseMismatch(Exception):
    code = "warehouse_mismatch"
    retryable = False


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def target(name: str) -> str:
    return f"{SCHEMA}.{q(name)}"


def pg_type(t: pa.DataType) -> str:
    if pa.types.is_integer(t):
        return "BIGINT"
    if pa.types.is_floating(t):
        return "DOUBLE PRECISION"
    if pa.types.is_decimal(t):
        return f"NUMERIC({t.precision}, {t.scale})"
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_timestamp(t):
        return "TIMESTAMPTZ" if t.tz else "TIMESTAMP"
    return "TEXT"


def _create(cur, ds: Dataset, table: pa.Table) -> None:
    parts = [f"{q(f.name)} {pg_type(f.type)}" for f in table.schema]
    if ds.primary_key:
        parts.append(f"PRIMARY KEY ({', '.join(q(k) for k in ds.primary_key)})")
    rels = ds.relationships or []
    for r in rels:
        parts.append(f"FOREIGN KEY ({q(r['column'])}) REFERENCES {target(r['dimension'])} ({q(r['key'])})")
    cur.execute(f"CREATE TABLE {target(ds.name)} ({', '.join(parts)})")
    for r in rels:
        column = r["column"]
        index = f"ix_{ds.name}_{column}"[:63]
        cur.execute(f"CREATE INDEX {q(index)} ON {target(ds.name)} ({q(column)})")


def _load(cur, ds: Dataset, table: pa.Table) -> None:
    cols = table.column_names
    with cur.copy(f"COPY {target(ds.name)} ({', '.join(q(c) for c in cols)}) FROM STDIN") as copy:
        for row in table.to_pylist():
            copy.write_row([json.dumps(v, default=str) if isinstance(v, dict | list) else v for v in row.values()])


def _lake_stats(table: pa.Table) -> dict:
    total = None
    if AMOUNT in table.column_names:
        total = pc.sum(table.column(AMOUNT).cast(pa.float64())).as_py() or 0.0
    return {"rows": table.num_rows, "amount": total}


def _warehouse_stats(cur, name: str, has_amount: bool) -> dict:
    expr = f"count(*), COALESCE(sum({q(AMOUNT)}), 0)::float8" if has_amount else "count(*), NULL"
    n, total = cur.execute(f"SELECT {expr} FROM {target(name)}").fetchone()
    return {"rows": n, "amount": total}


def _compare(name: str, lake: dict, wh: dict) -> list[str]:
    out = []
    if lake["rows"] != wh["rows"]:
        out.append(f"{name}: {lake['rows']} rows in Gold, {wh['rows']} in the warehouse")
    if lake["amount"] is not None and abs(lake["amount"] - (wh["amount"] or 0)) > 0.01:
        out.append(f"{name}: sum of amount {lake['amount']:.2f} in Gold, {wh['amount']:.2f} in the warehouse")
    return out


def _foreign_dependents(cur, names: set[str]) -> list[str]:
    rows = cur.execute("""SELECT DISTINCT cl.relname, ref.relname FROM pg_constraint c JOIN pg_class cl ON c.conrelid = cl.oid
                          JOIN pg_class ref ON c.confrelid = ref.oid JOIN pg_namespace n ON cl.relnamespace = n.oid
                          WHERE c.contype = 'f' AND n.nspname = %s""", (SCHEMA,)).fetchall()
    return sorted(f"{a} (uses {b})" for a, b in rows if b in names and a not in names)


def _publish(url: str, items: list[tuple[Dataset, DatasetVersion, pa.Table]]) -> list[dict]:
    names = {ds.name for ds, _, _ in items}
    with psycopg.connect(url, autocommit=False, connect_timeout=10) as conn, conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
        others = _foreign_dependents(cur, names)
        if others:
            raise ValueError(f"Publish these tables together with their dimensions: {', '.join(others)}")
        for ds, _, _ in reversed(items):
            cur.execute(f"DROP TABLE IF EXISTS {target(ds.name)}")
        for ds, _, table in items:
            _create(cur, ds, table)
            _load(cur, ds, table)
        report, gaps = [], []
        for ds, dv, table in items:
            lake = _lake_stats(table)
            wh = _warehouse_stats(cur, ds.name, lake["amount"] is not None)
            gaps += _compare(ds.name, lake, wh)
            report.append({"table": f"{SCHEMA}.{ds.name}", "dataset": ds.qualified_name, "version": dv.version, "role": ds.model_role,
                           "rows": wh["rows"], "gold_rows": lake["rows"], "amount": wh["amount"], "gold_amount": lake["amount"]})
        if gaps:
            raise WarehouseMismatch("The warehouse does not match Gold: " + "; ".join(gaps))
    return report


def _parents_first(items: list[tuple[Dataset, DatasetVersion]]) -> list[tuple[Dataset, DatasetVersion]]:
    """Snowflake: a parent dimension is created before the dimensions that reference it."""
    out, seen = [], set()
    by_name = {ds.name: (ds, dv) for ds, dv in items}

    def visit(ds: Dataset, dv: DatasetVersion) -> None:
        if ds.name in seen:
            return
        seen.add(ds.name)
        for r in ds.relationships or []:
            if r.get("dimension") in by_name:
                visit(*by_name[r["dimension"]])
        out.append((ds, dv))

    for ds, dv in items:
        visit(ds, dv)
    return out


def publish(db: Session, run: PipelineRun, pipeline: Pipeline, written: list[tuple[Dataset, DatasetVersion]]) -> dict:
    """Copy Gold tables to the warehouse. A publication is recorded whether it succeeds or not."""
    url = get_settings().warehouse_url
    started = utcnow()
    pub = WarehousePublication(pipeline_id=pipeline.id, pipeline_name=pipeline.name, run_id=run.id, status="running", tables=[], started_at=started)
    ordered = _parents_first(sorted(written, key=lambda x: ROLE_ORDER.get(x[0].model_role, 3)))
    try:
        if not url:
            raise ValueError("The warehouse is not configured: set ORBIT_WAREHOUSE_URL")
        missing = [r["dimension"] for ds, _ in ordered for r in ds.relationships or [] if r["dimension"] not in {d.name for d, _ in ordered}]
        if missing:
            raise ValueError(f"Publish the dimension(s) {', '.join(sorted(set(missing)))} with their facts")
        keys = {d.name: (d.primary_key or [None])[0] for d, _ in ordered}
        for ds, _ in ordered:
            ds.relationships = [{**r, "key": keys[r["dimension"]]} for r in ds.relationships or []] or None
        report = _publish(url, [(ds, dv, catalog.read_table(dv)) for ds, dv in ordered])
    except Exception as exc:
        pub.status, pub.error_message, pub.finished_at = "failed", str(exc)[:2000], utcnow()
        db.add(pub)
        db.commit()
        raise
    pub.status, pub.tables, pub.finished_at = "succeeded", report, utcnow()
    db.add(pub)
    db.commit()
    return {"message": f"{len(report)} table(s) published to the warehouse, totals match Gold", "details": {"publication_id": pub.id, "tables": report}}


def history(db: Session, limit: int = 50) -> list[WarehousePublication]:
    return list(db.scalars(select(WarehousePublication).order_by(WarehousePublication.started_at.desc()).limit(limit)))
