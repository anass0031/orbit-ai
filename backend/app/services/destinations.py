"""Destination nodes: executed by the pipeline run after the dataset outputs are written.

Each node produces an *artifact* on the run: {node_id, type, label, status: succeeded|failed|skipped, message, details}.
`on_error` (per node): "fail" (default; the run fails, datasets already written are kept) or "warn" (the run continues).
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as pacsv
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.serialize import jsonable
from app.lakehouse import catalog
from app.lakehouse.storage import get_storage
from app.models import DataSource, Pipeline, PipelineRun, User
from app.processing import params as P
from app.services import notify

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MIME = {"csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "json": "application/json", "parquet": "application/octet-stream"}


class EffectFailed(Exception):
    code = "destination_failed"
    retryable = True

    def __init__(self, node_id: str, message: str):
        super().__init__(message)
        self.node_id = node_id


def render(template: str, params: dict) -> str:
    def rep(m):
        v = params.get(m.group(1), {}).get("value")
        return "" if v is None else str(v)
    return P.PLACEHOLDER.sub(rep, template or "")


def rows_of(table: pa.Table, limit: int | None = None) -> tuple[list[dict], list[list]]:
    t = table.slice(0, limit) if limit else table
    cols = [{"name": f.name, "type": _logical(f.type)} for f in t.schema]
    data = t.to_pylist()
    return cols, [[jsonable(r[c["name"]]) for c in cols] for r in data]


def _logical(t: pa.DataType) -> str:
    if pa.types.is_integer(t):
        return "integer"
    if pa.types.is_floating(t) or pa.types.is_decimal(t):
        return "double"
    if pa.types.is_boolean(t):
        return "boolean"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_timestamp(t):
        return "timestamp"
    return "string"


# ── files ────────────────────────────────────────────────────────────────
def file_bytes(table: pa.Table, fmt: str) -> bytes:
    if fmt == "csv":
        buf = io.BytesIO()
        pacsv.write_csv(table, buf)
        return buf.getvalue()
    if fmt == "parquet":
        return catalog.to_parquet_bytes(table)
    df = table.to_pandas()
    if fmt == "json":
        return df.to_json(orient="records", date_format="iso", force_ascii=False).encode("utf8")
    for c in df.columns:  # Excel has no time zones
        if hasattr(df[c], "dt") and getattr(df[c].dt, "tz", None) is not None:
            df[c] = df[c].dt.tz_localize(None)
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")
    return buf.getvalue()


def export_file(ctx: dict, node: dict, table: pa.Table) -> dict:
    c, run, p = node["config"], ctx["run"], ctx["pipeline"]
    fmt = c.get("format") or "csv"
    name = P.text(c.get("filename") or "export_{{run_date}}", ctx["params"])
    data = file_bytes(table, fmt)
    key = f"exports/{p.id}/{run.id}/{name}.{fmt}"
    get_storage().put_bytes(key, data, MIME[fmt])
    details = {"key": key, "filename": f"{name}.{fmt}", "size": len(data), "rows": table.num_rows, "format": fmt}
    shared = get_settings().export_dir
    if shared and c.get("copy_to_shared_folder", True):
        folder = Path(shared) / re.sub(r"[^A-Za-z0-9_-]", "_", p.name)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.{fmt}").write_bytes(data)
        details["shared_copy"] = str(folder / f"{name}.{fmt}")
    return {"message": f"{name}.{fmt} · {table.num_rows:,} rows · {len(data):,} bytes", "details": details}


# ── databases ────────────────────────────────────────────────────────────
def _sql_type(t: pa.DataType, dialect: str, key: bool) -> str:
    if pa.types.is_integer(t):
        return "BIGINT"
    if pa.types.is_floating(t) or pa.types.is_decimal(t):
        return "DOUBLE PRECISION" if dialect == "postgres" else "DOUBLE"
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_timestamp(t):
        return ("TIMESTAMPTZ" if t.tz else "TIMESTAMP") if dialect == "postgres" else "DATETIME(6)"
    return "VARCHAR(255)" if key and dialect == "mysql" else "TEXT"


def _connect(src: DataSource):
    from app.services.sources import load_secrets

    cfg, sec = src.config or {}, load_secrets(src)
    if src.connector_type == "postgres":
        import psycopg

        return psycopg.connect(host=cfg.get("host"), port=int(cfg.get("port") or 5432), dbname=cfg.get("database"),
                               user=cfg.get("username"), password=sec.get("password"), connect_timeout=10,
                               application_name="orbit-ai-writer", autocommit=False)
    import pymysql

    return pymysql.connect(host=cfg.get("host"), port=int(cfg.get("port") or 3306), user=cfg.get("username"),
                           password=sec.get("password") or "", database=cfg.get("database"), connect_timeout=10,
                           charset="utf8mb4", autocommit=False)


def database_output(ctx: dict, node: dict, table: pa.Table) -> dict:
    c = node["config"]
    src = ctx["db"].get(DataSource, c["source_id"])
    if not src.write_enabled:
        raise ValueError(f"Writing to '{src.name}' is not allowed (enable it on the source page)")
    dialect = src.connector_type
    q = (lambda n: f'"{n}"') if dialect == "postgres" else (lambda n: f"`{n}`")
    bad = [n for n in table.column_names if not IDENT.match(n)]
    if bad:
        raise ValueError(f"Column name '{bad[0]}' cannot be written to a database: rename it first")
    schema = c.get("schema") or ("public" if dialect == "postgres" else None)
    target = f"{q(schema)}.{q(c['table'])}" if schema else q(c["table"])
    mode, keys = c.get("mode") or "insert", c.get("keys") or []
    cols = table.column_names
    conn = _connect(src)
    try:
        cur = conn.cursor()
        defs = [f"{q(n)} {_sql_type(table.schema.field(n).type, dialect, n in keys)}" for n in cols]
        if keys:
            defs.append(f"PRIMARY KEY ({', '.join(q(k) for k in keys)})")
        cur.execute(f"CREATE TABLE IF NOT EXISTS {target} ({', '.join(defs)})")
        cur.execute(f"SELECT * FROM {target} WHERE 1 = 0")
        existing = [d[0] for d in cur.description]
        added = [n for n in cols if n not in existing]
        for n in added:
            cur.execute(f"ALTER TABLE {target} ADD COLUMN {q(n)} {_sql_type(table.schema.field(n).type, dialect, False)}")
        if mode == "replace":
            cur.execute(f"DELETE FROM {target}")
        ph = "%s"
        sql = f"INSERT INTO {target} ({', '.join(q(n) for n in cols)}) VALUES ({', '.join([ph] * len(cols))})"
        if mode == "upsert":
            upd = [n for n in cols if n not in keys] or keys[:1]
            sql += (f" ON CONFLICT ({', '.join(q(k) for k in keys)}) DO UPDATE SET " + ", ".join(f"{q(n)} = EXCLUDED.{q(n)}" for n in upd)
                    if dialect == "postgres" else " ON DUPLICATE KEY UPDATE " + ", ".join(f"{q(n)} = VALUES({q(n)})" for n in upd))
        rows = [tuple(json.dumps(v, default=str) if isinstance(v, dict | list) else v for v in r.values()) for r in table.to_pylist()]
        for i in range(0, len(rows), 1000):
            cur.executemany(sql, rows[i:i + 1000])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"message": f"{len(rows):,} row(s) → {src.name} {target} ({mode})" + (f" · added column(s) {', '.join(added)}" if added else ""),
            "details": {"source": src.name, "table": target, "mode": mode, "rows": len(rows), "added_columns": added}}


# ── REST / Kafka ─────────────────────────────────────────────────────────
def rest_output(ctx: dict, node: dict, table: pa.Table) -> dict:
    from app.services.sources import connector_for

    c = node["config"]
    method, batch = c.get("method") or "POST", int(c.get("batch_size") or 500)
    headers, auth = {"Content-Type": "application/json", "User-Agent": "ORBIT-AI/1.0"}, None
    if c.get("source_id"):
        conn = connector_for(ctx["db"].get(DataSource, c["source_id"]))
        client = conn._client()
        headers.update({k: v for k, v in client.headers.items() if k.lower() in ("authorization",) or k.lower().startswith("x-")})
        auth = client.auth
        client.close()
        url = conn._url(c.get("path") or "")
    else:
        url = c["url"]
    for h in c.get("headers") or []:
        if h.get("name"):
            headers[str(h["name"])] = render(str(h.get("value") or ""), ctx["params"])
    _, data = rows_of(table)
    names = table.column_names
    records = [dict(zip(names, r, strict=True)) for r in data]
    wrap = c.get("wrapper_key") or None
    calls, statuses = [], {}
    chunks = [records[i:i + batch] for i in range(0, len(records), batch)] if (c.get("mode") or "batch") == "batch" else [[r] for r in records]
    if len(chunks) > 10_000:
        raise ValueError("Too many requests (more than 10,000): use batch mode or a bigger batch size")
    for chunk in chunks:
        body = chunk if (c.get("mode") or "batch") == "batch" else chunk[0]
        if wrap:
            body = {wrap: body}
        r = notify.http_send(method, url, json=body, headers=headers, auth=auth)
        statuses[r.status_code] = statuses.get(r.status_code, 0) + 1
        calls.append(r.status_code)
        if r.status_code >= 400:
            raise ValueError(f"{method} {url} answered HTTP {r.status_code}: {r.text[:200]}")
    return {"message": f"{len(records):,} record(s) sent in {len(calls)} request(s) to {url}",
            "details": {"url": url, "method": method, "requests": len(calls), "records": len(records), "statuses": statuses}}


def kafka_output(ctx: dict, node: dict, table: pa.Table) -> dict:
    import confluent_kafka as ck

    from app.connectors.kafka import KafkaConnector
    from app.services.sources import load_secrets
    from app.services.streaming import platform

    c = node["config"]
    if c.get("source_id"):
        src = ctx["db"].get(DataSource, c["source_id"])
        k = KafkaConnector(src.config or {}, load_secrets(src))
    else:
        k = platform()
    conf = k.client_conf()
    created = False
    if c.get("create_topic", True):  # brokers usually refuse to auto-create topics: create it like the demo producer does
        md = k._metadata()
        if c["topic"] not in md.topics:
            nt = ck.admin.NewTopic(c["topic"], num_partitions=int(c.get("partitions") or 1),
                                   replication_factor=min(3, max(1, len(md.brokers))))
            try:
                admin = k.admin()  # keep a reference: the client must live until the creation completes
                admin.create_topics([nt], operation_timeout=10, request_timeout=15)[c["topic"]].result(timeout=20)
                created = True
            except ck.KafkaException as exc:
                err = exc.args[0] if exc.args else exc
                if getattr(err, "code", lambda: None)() != ck.KafkaError.TOPIC_ALREADY_EXISTS:
                    raise ValueError(f"Kafka refused to create the topic {c['topic']}: {err}") from exc
    producer = ck.Producer({**conf, "acks": "all", "linger.ms": 20, "enable.idempotence": True})
    errors: list[str] = []

    def done(err, _msg):
        if err is not None:
            errors.append(str(err))

    cols, data = rows_of(table)
    names = [x["name"] for x in cols]
    key_col = c.get("key_column")
    for r in data:
        rec = dict(zip(names, r, strict=True))
        producer.produce(c["topic"], value=json.dumps(rec, default=str).encode("utf8"),
                         key=str(rec.get(key_col)).encode("utf8") if key_col and rec.get(key_col) is not None else None, on_delivery=done)
        producer.poll(0)
    remaining = producer.flush(30)
    if remaining or errors:
        raise ValueError(f"{remaining} message(s) not delivered" + (f": {errors[0]}" if errors else ""))
    return {"message": f"{len(data):,} message(s) published to {c['topic']}" + (" (topic created)" if created else ""),
            "details": {"topic": c["topic"], "messages": len(data), "topic_created": created}}


# ── warehouse ────────────────────────────────────────────────────────────
def warehouse_publish(ctx: dict, node: dict, table: pa.Table) -> dict:
    from app.processing.spec import inputs_of, node_of
    from app.services import warehouse

    ups = [node_of(u) for u in inputs_of(ctx["graph"], node["id"])]
    return warehouse.publish(ctx["db"], ctx["run"], ctx["pipeline"], [ctx["written"][u] for u in ups])


# ── e-mail ───────────────────────────────────────────────────────────────
def _html_table(cols: list[dict], rows: list[list]) -> str:
    def esc(v):
        return str("" if v is None else v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    head = "".join(f"<th style='text-align:left;padding:4px 8px;border-bottom:1px solid #ccc'>{esc(x['name'])}</th>" for x in cols)
    body = "".join("<tr>" + "".join(f"<td style='padding:4px 8px;border-bottom:1px solid #eee'>{esc(v)}</td>" for v in r) + "</tr>"
                   for r in rows)
    return f"<table style='border-collapse:collapse;font-family:sans-serif;font-size:13px'><tr>{head}</tr>{body}</table>"


def email_report(ctx: dict, node: dict, table: pa.Table) -> dict:
    c, p = node["config"], ctx["pipeline"]
    to = [t.strip() for t in (c["to"] if isinstance(c["to"], list) else str(c["to"]).split(",")) if t.strip()]
    subject = render(c.get("subject") or f"{p.name} — {{{{run_date}}}}", ctx["params"])
    include = c.get("include") or "table"
    max_rows = int(c.get("max_rows") or 50)
    cols, rows = rows_of(table, max_rows)
    intro = render(c.get("message") or "", ctx["params"])
    link = f"{get_settings().public_url.rstrip('/')}/runs/{ctx['run'].id}"
    text = (f"{intro}\n\n" if intro else "") + f"{table.num_rows:,} row(s) — pipeline '{p.name}'.\n{link}\n"
    html = None
    if include in ("table", "both"):
        text += "\n" + "\n".join(" | ".join(str(v) for v in r) for r in [[x["name"] for x in cols], *rows])
        html = (f"<p>{intro}</p>" if intro else "") + f"<p>{table.num_rows:,} row(s) — pipeline <b>{p.name}</b>"
        html += f"{' (first ' + str(max_rows) + ' shown)' if table.num_rows > max_rows else ''}.</p>{_html_table(cols, rows)}"
        html += f"<p><a href='{link}'>Open the run in ORBIT</a></p>"
    files = []
    if include in ("csv", "both"):
        files.append((f"{re.sub(r'[^A-Za-z0-9_-]', '_', p.name)}.csv", file_bytes(table.slice(0, 100_000), "csv"), "text/csv"))
    notify.send_email(to, subject, text, html, files)
    return {"message": f"sent to {', '.join(to)}", "details": {"to": to, "subject": subject, "rows": table.num_rows,
                                                              "attachment": bool(files)}}


RUNNERS = {"export_file": export_file, "database_output": database_output, "rest_output": rest_output,
           "kafka_output": kafka_output, "warehouse_publish": warehouse_publish, "email_report": email_report}


def run_effects(db: Session, *, run: PipelineRun, pipeline: Pipeline, user: User, effects: list[tuple[dict, pa.Table]],
                written: dict, params: dict, log, now) -> list[dict]:
    """Execute the destination nodes in order. Returns the artifacts; raises EffectFailed on a blocking failure."""
    ctx = {"db": db, "run": run, "pipeline": pipeline, "user": user, "graph": run.graph_snapshot, "written": written,
           "params": params, "now": now}
    artifacts = []
    for node, table in effects:
        label = node.get("label") or node["type"]
        policy = node["config"].get("on_error") or "fail"
        art = {"node_id": node["id"], "type": node["type"], "label": label}
        try:
            out = RUNNERS[node["type"]](ctx, node, table)
            art.update(status="succeeded", **out)
            log(f"Destination '{label}': {out['message']}")
        except Exception as exc:  # noqa: BLE001 - every failure becomes a readable artifact
            msg = str(getattr(exc, "message", None) or exc).strip().splitlines()[0][:500] if str(exc).strip() else type(exc).__name__
            art.update(status="failed", message=msg, details={"error_class": type(exc).__name__})
            log(f"Destination '{label}' failed: {msg}", level="error" if policy == "fail" else "warning")
            artifacts.append(art)
            if policy == "fail":
                run.artifacts = artifacts
                raise EffectFailed(node["id"], f"Destination '{label}' failed: {msg}") from exc
            continue
        artifacts.append(art)
    return artifacts
