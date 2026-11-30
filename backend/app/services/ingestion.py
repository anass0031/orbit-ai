"""Ingestion jobs and runs: source object (table, endpoint, topic) → Bronze dataset version.

Modes
- full        : one complete load, on demand. Each run writes a new version that REPLACES the data.
- scheduled   : a complete load every N minutes (scheduler).
- incremental : every N minutes, only rows whose watermark column (e.g. updated_at) is greater than the last value
                loaded; the new rows are APPENDED to the previous version and the watermark advances.
- streaming   : Kafka micro-batches every N seconds, appended to Bronze; offsets are committed only after the Bronze
                version is committed (at-least-once).
Every run applies the Bronze dataset's quality rules before writing (warn / quarantine / block).
"""
from __future__ import annotations

import json
from datetime import timedelta

import pyarrow as pa
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.base import DataError
from app.connectors.inference import columns_of, snake
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.logging import get_correlation_id
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.lakehouse import catalog
from app.lakehouse.storage import get_storage
from app.models import DataSource, IngestionJob, IngestionRun, SourceObject, User
from app.services.audit import audit
from app.services.quality import apply_rules, persist, write_quarantine
from app.services.runs import Cancelled, RunTracker, ensure_retry_allowed, request_cancel
from app.services.sources import connector_class, connector_for, get_source

META_COLUMNS = ("_ingested_at", "_source", "_ingestion_run_id")
STREAM_INTERVAL_DEFAULT_S = 30
STREAM_INTERVAL_RANGE_S = (5, 3600)
SCHEDULE_RANGE_MIN = (1, 7 * 24 * 60)


def object_label(obj: SourceObject) -> str:
    """Short default dataset name: table without schema, last endpoint segment, topic."""
    if obj.object_type in ("table", "view"):
        return obj.name.split(".")[-1]
    return obj.name.strip("/").split("/")[-1] or obj.name


def is_repeating(job: IngestionJob) -> bool:
    return job.mode in ("scheduled", "incremental") and bool(job.schedule_interval_minutes)


def get_job(db: Session, job_id: str) -> IngestionJob:
    j = db.get(IngestionJob, job_id)
    if j is None:
        raise NotFound("Ingestion job not found")
    return j


def get_run(db: Session, run_id: str) -> IngestionRun:
    r = db.get(IngestionRun, run_id)
    if r is None:
        raise NotFound("Ingestion run not found")
    return r


def create_job(db: Session, user: User, *, source_id: str, source_object_id: str | None, name: str | None, mode: str,
               destination_name: str | None, watermark_column: str | None, schedule_interval_minutes: int | None,
               batch_interval_seconds: int | None = None, max_batch_messages: int | None = None) -> IngestionJob:
    src = get_source(db, source_id)
    if src.status != "active":
        raise ValidationFailed(f"Source '{src.name}' is {src.status}: activate it (after a successful test) before creating jobs")
    cls = connector_class(src.connector_type)
    allowed = set(cls.modes) | ({"scheduled"} if "full" in cls.modes else set())
    if mode not in allowed:
        raise ValidationFailed(f"Mode '{mode}' is not supported by {cls.label} (supported: {', '.join(sorted(allowed))})",
                               details=[{"field": "mode", "message": "unsupported mode"}])
    objs = db.scalars(select(SourceObject).where(SourceObject.source_id == src.id)).all()
    obj = next((o for o in objs if o.id == source_object_id), None) if source_object_id else (objs[0] if len(objs) == 1 else None)
    if obj is None:
        raise ValidationFailed("Choose which discovered object (table, endpoint or topic) to ingest — run discovery first",
                               details=[{"field": "source_object_id", "message": "required"}])
    if not obj.schema:
        raise ValidationFailed(f"'{obj.name}' has no discovered schema; refresh discovery first",
                               details=[{"field": "source_object_id", "message": "no schema"}])
    if mode == "incremental":
        if not watermark_column:
            raise ValidationFailed("Incremental mode needs a watermark column (e.g. updated_at)",
                                   details=[{"field": "watermark_column", "message": "required for incremental"}])
        if watermark_column not in {c["name"] for c in obj.schema}:
            raise ValidationFailed(f"Column '{watermark_column}' is not in the discovered schema",
                                   details=[{"field": "watermark_column", "message": "unknown column"}])
    if mode in ("scheduled", "incremental"):
        lo, hi = SCHEDULE_RANGE_MIN
        if mode == "scheduled" and not schedule_interval_minutes:
            raise ValidationFailed("Scheduled mode needs an interval",
                                   details=[{"field": "schedule_interval_minutes", "message": "required"}])
        if schedule_interval_minutes is not None and not lo <= schedule_interval_minutes <= hi:
            raise ValidationFailed(f"The interval must be between {lo} and {hi} minutes",
                                   details=[{"field": "schedule_interval_minutes", "message": f"{lo}–{hi}"}])
    else:
        schedule_interval_minutes = None  # only scheduled and incremental jobs repeat
    cfg: dict = {}
    if mode == "streaming":
        lo, hi = STREAM_INTERVAL_RANGE_S
        interval = batch_interval_seconds or STREAM_INTERVAL_DEFAULT_S
        if not lo <= interval <= hi:
            raise ValidationFailed(f"The batch interval must be between {lo} and {hi} seconds",
                                   details=[{"field": "batch_interval_seconds", "message": f"{lo}–{hi} seconds"}])
        if max_batch_messages is not None and not 1 <= max_batch_messages <= 50000:
            raise ValidationFailed("Max messages per batch must be between 1 and 50,000",
                                   details=[{"field": "max_batch_messages", "message": "1–50,000"}])
        cfg = {"batch_interval_seconds": interval, "max_batch_messages": max_batch_messages}
    dest = snake(destination_name or f"{src.name}_{object_label(obj)}")
    catalog.validate_dataset_name(dest)
    dup = db.scalar(select(IngestionJob).where(IngestionJob.source_object_id == obj.id, IngestionJob.destination_name == dest))
    if dup:
        raise Conflict(f"Job '{dup.name}' already loads this object into bronze.{dest}",
                       details=[{"field": "destination_name", "message": "already used for this object"}])
    job = IngestionJob(source_id=src.id, source_object_id=obj.id, name=name or f"{src.name} → bronze.{dest}", mode=mode,
                       destination_name=dest, watermark_column=watermark_column if mode == "incremental" else None,
                       schedule_interval_minutes=schedule_interval_minutes, owner_id=user.id, config=cfg,
                       next_run_at=utcnow() if (schedule_interval_minutes or mode == "streaming") else None)
    db.add(job)
    db.flush()
    if mode == "streaming":  # one consumer group per job: its committed offsets are the job's position in the topic
        job.config = {**cfg, "consumer_group": f"orbit-{job.id[:12]}"}
    audit(db, actor=user, action="ingestion_job.create", resource_type="ingestion_job", resource_id=job.id,
          details={"source": src.name, "object": obj.name, "mode": mode, "destination": f"bronze.{dest}"})
    return job


def enqueue_run(db: Session, job: IngestionJob, *, user_id: str | None, trigger: str,
                retry_of: IngestionRun | None = None) -> IngestionRun:
    busy = db.scalar(select(IngestionRun).where(IngestionRun.job_id == job.id, IngestionRun.status.in_(("queued", "running"))))
    if busy:
        raise Conflict("This job already has a queued or running run", details={"run_id": busy.id})
    run = IngestionRun(job_id=job.id, status="queued", trigger=trigger, triggered_by_id=user_id,
                       correlation_id=get_correlation_id(), attempt=(retry_of.attempt + 1) if retry_of else 1,
                       retry_of_id=retry_of.id if retry_of else None,
                       logs=[{"ts": utcnow().isoformat(timespec="seconds"), "level": "info", "msg": f"Run queued ({trigger})"}])
    db.add(run)
    db.flush()
    return run


def start(db: Session, run: IngestionRun) -> IngestionRun:
    """Commit the queued run and hand it to the worker (or run it in-process in eager mode)."""
    from app.core.errors import ServiceUnavailable
    from app.worker.dispatch import dispatch

    db.commit()
    try:
        dispatch("ingestion", run.id)
    except ServiceUnavailable as exc:
        run.status, run.finished_at = "failed", utcnow()
        run.error_class, run.error_message, run.retryable = "queue_unavailable", exc.message, True
        db.commit()
        raise
    db.refresh(run)
    return run


def trigger_now(db: Session, user: User, job: IngestionJob) -> IngestionRun:
    if job.status != "active":
        raise ValidationFailed("The job is paused; resume it first")
    src = db.get(DataSource, job.source_id)
    if src.status != "active":
        raise ValidationFailed(f"Source '{src.name}' is {src.status}")
    run = enqueue_run(db, job, user_id=user.id, trigger="manual")
    audit(db, actor=user, action="ingestion.run", resource_type="ingestion_job", resource_id=job.id, details={"run_id": run.id})
    return start(db, run)


def retry(db: Session, user: User, run: IngestionRun) -> IngestionRun:
    ensure_retry_allowed(run)
    new = enqueue_run(db, db.get(IngestionJob, run.job_id), user_id=user.id, trigger="retry", retry_of=run)
    audit(db, actor=user, action="ingestion.retry", resource_type="ingestion_run", resource_id=run.id, details={"new_run_id": new.id})
    return start(db, new)


def cancel(db: Session, user: User, run: IngestionRun) -> IngestionRun:
    request_cancel(run)
    audit(db, actor=user, action="ingestion.cancel", resource_type="ingestion_run", resource_id=run.id)
    db.commit()
    return run


# ── execution (Celery worker) ─────────────────────────────────────────────
def _normalise(table: pa.Table) -> pa.Table:
    """snake_case column names (unique), so Bronze columns are easy to use in SQL."""
    out, seen = [], set()
    for c in table.column_names:
        n = snake(c)
        base, k = n, 2
        while n in seen:
            n, k = f"{base}_{k}", k + 1
        seen.add(n)
        out.append(n)
    return table.rename_columns(out)


def _with_metadata(table: pa.Table, run_id: str, source_name: str) -> pa.Table:
    n = table.num_rows
    for c in META_COLUMNS:
        if c in table.column_names:
            table = table.drop([c])
    table = table.append_column("_ingested_at", pa.array([utcnow()] * n, type=pa.timestamp("us", tz="UTC")))
    table = table.append_column("_source", pa.array([source_name] * n, type=pa.string()))
    return table.append_column("_ingestion_run_id", pa.array([run_id] * n, type=pa.string()))


def _schema(table: pa.Table, obj: SourceObject | None) -> list[dict]:
    """Catalogue schema: type from the data, source type / key from discovery, technical columns flagged."""
    src = {snake(c["name"]): c for c in (obj.schema if obj else [])}
    meta = {"_ingested_at": "When the row was written to Bronze (UTC)", "_source": "Name of the source",
            "_ingestion_run_id": "Identifier of the ingestion run"}
    out = []
    for c in columns_of(table.schema):
        d = src.get(c["name"], {})
        out.append({**c, **({"source_name": d["name"]} if d.get("name") else {}),
                    **({"source_type": d["source_type"]} if d.get("source_type") else {}),
                    **({"primary_key": True} if d.get("primary_key") else {}),
                    **({"metadata": True, "description": meta[c["name"]]} if c["name"] in meta else {})})
    return out


def execute_ingestion_run(run_id: str) -> None:
    with SessionLocal() as db:
        run = db.get(IngestionRun, run_id)
        if run is None or run.status != "queued":
            return
        job = db.get(IngestionJob, run.job_id)
        src = db.get(DataSource, job.source_id)
        obj = db.get(SourceObject, job.source_object_id) if job.source_object_id else None
        user = db.get(User, run.triggered_by_id or job.owner_id or "")
        t = RunTracker(db, run, "ingestion")
        res = None
        written = None  # version file uploaded but not yet committed → deleted again if the run fails
        try:
            t.start()
            conn = connector_for(src)
            obj_name = obj.name if obj else src.name
            streaming = job.mode == "streaming"
            if streaming:
                cfg = job.config or {}
                conn = conn.with_options(group_id=cfg.get("consumer_group"), schema=obj.schema if obj else None,
                                         **({"max_batch_messages": cfg["max_batch_messages"]} if cfg.get("max_batch_messages") else {}))
            wm_from = job.watermark_value if job.mode == "incremental" else None
            t.log(f"Reading '{obj_name}' from {src.name} ({src.connector_type}) · mode {job.mode}"
                  + (f" · {job.watermark_column} > {wm_from}" if wm_from else "")
                  + (" · first load: all rows" if job.mode == "incremental" and not wm_from else "")
                  + (f" · consumer group {(job.config or {}).get('consumer_group')}" if streaming else ""))
            res = conn.read(obj_name, watermark_column=job.watermark_column if job.mode == "incremental" else None,
                            watermark_value=wm_from)
            for note in res.notes:
                t.log(note)
            t.check_cancel()
            table = _normalise(res.table)
            t.log(f"Read {table.num_rows:,} record(s), {table.num_columns} column(s)")

            if res.quarantined:
                key = f"quarantine/bronze_{job.destination_name}/{run.id}-source.jsonl"
                get_storage().put_bytes(key, "\n".join(json.dumps(q, default=str) for q in res.quarantined).encode(),
                                        "application/x-ndjson")
                run.records_quarantined = len(res.quarantined)
                run.quarantine_location = key
                t.log(f"{len(res.quarantined)} malformed record(s) set aside → {key}", level="warning")

            appending = job.mode in ("incremental", "streaming")
            if table.num_rows == 0 and appending:
                t.log("No new valid messages in this batch; Bronze unchanged" if streaming
                      else "No new rows since the last watermark; Bronze unchanged")
                if streaming:
                    run.watermark_from, run.watermark_to = res.meta.get("offsets_from"), res.watermark_max
                    job.watermark_value = res.watermark_max
                _finish_job(job, src)
                t.succeed(records_in=len(res.quarantined), records_out=0)
                db.commit()
                _ack(t, res)
                return
            if table.num_rows == 0:
                raise DataError("The source returned no rows")

            table = _with_metadata(table, run.id, src.name)
            ds = catalog.find_dataset(db, "bronze", job.destination_name)
            outcome = apply_rules(db, ds, table, log=t.log) if ds else None
            if outcome and outcome.blocking:
                persist(db, ds, outcome, version=None, trigger="ingestion")
                db.commit()
                raise DataError(f"Nothing was written to bronze.{job.destination_name}: {outcome.blocking}")
            if outcome and outcome.quarantined is not None and outcome.quarantined.num_rows:
                key = write_quarantine(f"quarantine/bronze_{job.destination_name}/{run.id}-quality.jsonl", outcome.quarantined)
                run.records_quarantined = (run.records_quarantined or 0) + outcome.quarantined.num_rows
                run.quarantine_location = run.quarantine_location or key
                table = outcome.table
            t.check_cancel()
            ds, dv = catalog.write_version(
                db, layer="bronze", name=job.destination_name, table=table, schema=_schema(table, obj), user=user,
                description=f"Raw data ingested from {src.name} / {obj_name}", ingestion_run_id=run.id, append=appending)
            written = dv
            if dv.schema_changes and any(dv.schema_changes.values()):
                t.log(f"Schema change on bronze.{ds.name}: {dv.schema_changes}", level="warning")
            t.log(f"Wrote bronze.{ds.name} v{dv.version}: {table.num_rows:,} new row(s)"
                  + (f", {dv.row_count:,} in total" if appending else ""))
            if outcome:
                persist(db, ds, outcome, version=dv.version, trigger="ingestion")
            run.dataset_version_id = dv.id
            job.destination_dataset_id = ds.id
            if job.mode == "incremental" and res.watermark_max:
                run.watermark_from, run.watermark_to = wm_from, res.watermark_max
                job.watermark_value = res.watermark_max
                t.log(f"Watermark advanced to {res.watermark_max}")
            if streaming:
                run.watermark_from, run.watermark_to = res.meta.get("offsets_from"), res.watermark_max
                job.watermark_value = res.watermark_max
            _finish_job(job, src)
            t.succeed(records_in=table.num_rows + len(res.quarantined), records_out=table.num_rows)
            audit(db, actor=user, action="dataset.write", resource_type="dataset", resource_id=ds.id,
                  details={"dataset": ds.qualified_name, "version": dv.version, "rows": table.num_rows, "ingestion_run_id": run.id})
            db.commit()
            written = None
            _ack(t, res)
        except Cancelled:
            _discard(written)
            t.cancelled()
            db.commit()
        except Exception as exc:  # noqa: BLE001 - any failure is recorded on the run
            _discard(written)
            t.fail(exc)
            db.commit()


def _discard(dv) -> None:
    if dv is not None:
        try:
            catalog.discard_version(dv)
        except Exception:  # noqa: BLE001 - best effort: an orphan file is harmless, the catalogue never points to it
            pass


def _finish_job(job: IngestionJob, src: DataSource) -> None:
    job.last_run_at = src.last_sync_at = utcnow()
    if is_repeating(job):
        job.next_run_at = utcnow() + timedelta(minutes=job.schedule_interval_minutes)


def _ack(t: RunTracker, res) -> None:
    """Commit the source position (Kafka offsets) only now that the Bronze version is committed."""
    if res is None or res.ack is None:
        return
    try:
        res.ack()
        t.log(f"Kafka offsets committed: {res.watermark_max}")
    except Exception as exc:  # noqa: BLE001 - the data is safe; the batch will be delivered again
        t.log(f"Bronze is committed but the offset commit failed ({exc}); this batch will be read again "
              "(at-least-once — deduplicate on kafka_partition + kafka_offset)", level="warning")
