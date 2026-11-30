"""Ingestion jobs (full, scheduled, incremental, streaming) and their runs."""
import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.errors import Conflict
from app.db.base import utcnow
from app.db.session import get_db
from app.lakehouse.storage import get_storage
from app.models import DataSource, IngestionJob, IngestionRun, User
from app.schemas.identity import Page
from app.schemas.sources import IngestionRunDetail, IngestionRunOut, JobCreate, JobOut, JobUpdate
from app.services import ingestion as ing
from app.services.audit import audit

router = APIRouter(tags=["ingestion"])


def _run_out(db: Session, run: IngestionRun, model=IngestionRunOut):
    job = db.get(IngestionJob, run.job_id)
    src = db.get(DataSource, job.source_id) if job else None
    out = model.model_validate(run)
    if job:
        out.job_name, out.job_mode, out.destination = job.name, job.mode, f"bronze.{job.destination_name}"
    out.source_name = src.name if src else None
    return out


# ── jobs ──────────────────────────────────────────────────────────────────
@router.get("/ingestion-jobs", response_model=list[JobOut])
def list_jobs(source_id: str | None = None, mode: str | None = None, db: Session = Depends(get_db),
              _: User = Depends(require("ingestion.read"))):
    q = select(IngestionJob)
    if source_id:
        q = q.where(IngestionJob.source_id == source_id)
    if mode:
        q = q.where(IngestionJob.mode == mode)
    return db.scalars(q.order_by(IngestionJob.created_at.desc())).all()


@router.post("/ingestion-jobs", status_code=201, summary="Create a job; full / incremental jobs can start right away")
def create_job(body: JobCreate, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    job = ing.create_job(db, user, source_id=body.source_id, source_object_id=body.source_object_id, name=body.name,
                         mode=body.mode, destination_name=body.destination_name, watermark_column=body.watermark_column,
                         schedule_interval_minutes=body.schedule_interval_minutes,
                         batch_interval_seconds=body.batch_interval_seconds, max_batch_messages=body.max_batch_messages)
    db.commit()
    run = None
    if body.run_now and body.mode != "streaming":  # streaming batches are started by the stream tick
        run = ing.trigger_now(db, user, job)
        if job.schedule_interval_minutes:  # the first scheduled run is this one
            db.refresh(job)
    db.refresh(job)
    return {"job": JobOut.model_validate(job), "run": _run_out(db, run) if run else None}


@router.get("/ingestion-jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db), _: User = Depends(require("ingestion.read"))):
    return ing.get_job(db, job_id)


@router.patch("/ingestion-jobs/{job_id}", response_model=JobOut, summary="Change the schedule or the stream settings")
def update_job(job_id: str, body: JobUpdate, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    job = ing.get_job(db, job_id)
    changes = body.model_dump(exclude_unset=True)
    if "schedule_interval_minutes" in changes:
        if job.mode not in ("scheduled", "incremental"):
            raise Conflict("Only scheduled and incremental jobs have an interval")
        if job.mode == "scheduled" and not changes["schedule_interval_minutes"]:
            raise Conflict("A scheduled job needs an interval")
        job.schedule_interval_minutes = changes["schedule_interval_minutes"]
        job.next_run_at = utcnow() if job.schedule_interval_minutes else None
    stream = {k: v for k, v in changes.items() if k in ("batch_interval_seconds", "max_batch_messages")}
    if stream:
        from app.services.streaming import update_job as update_stream

        update_stream(db, user, job, stream)
    audit(db, actor=user, action="ingestion_job.update", resource_type="ingestion_job", resource_id=job.id, details=changes)
    db.commit()
    return job


@router.post("/ingestion-jobs/{job_id}/run", response_model=IngestionRunOut, status_code=202, summary="Run the job now")
def run_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    return _run_out(db, ing.trigger_now(db, user, ing.get_job(db, job_id)))


@router.post("/ingestion-jobs/{job_id}/pause", response_model=JobOut)
def pause_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    job = ing.get_job(db, job_id)
    job.status = "paused"
    audit(db, actor=user, action="ingestion_job.pause", resource_type="ingestion_job", resource_id=job.id)
    db.commit()
    return job


@router.post("/ingestion-jobs/{job_id}/resume", response_model=JobOut)
def resume_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    job = ing.get_job(db, job_id)
    job.status = "active"
    if ing.is_repeating(job) or job.mode == "streaming":
        job.next_run_at = utcnow()
    audit(db, actor=user, action="ingestion_job.resume", resource_type="ingestion_job", resource_id=job.id)
    db.commit()
    return job


@router.post("/ingestion-jobs/{job_id}/reset-watermark", response_model=JobOut,
             summary="Forget the incremental watermark: the next run reloads every row")
def reset_watermark(job_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    job = ing.get_job(db, job_id)
    if job.mode != "incremental":
        raise Conflict("Only incremental jobs have a watermark")
    audit(db, actor=user, action="ingestion_job.reset_watermark", resource_type="ingestion_job", resource_id=job.id,
          details={"previous": job.watermark_value})
    job.watermark_value = None
    db.commit()
    return job


@router.delete("/ingestion-jobs/{job_id}", status_code=204)
def delete_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    job = ing.get_job(db, job_id)
    if db.scalar(select(IngestionRun).where(IngestionRun.job_id == job.id, IngestionRun.status.in_(("queued", "running")))):
        raise Conflict("The job has a queued or running run; cancel it first")
    audit(db, actor=user, action="ingestion_job.delete", resource_type="ingestion_job", resource_id=job.id, details={"name": job.name})
    db.delete(job)
    db.commit()


# ── runs ──────────────────────────────────────────────────────────────────
@router.get("/ingestion-runs", response_model=Page, summary="Ingestion runs, newest first")
def list_runs(job_id: str | None = None, source_id: str | None = None, status: str | None = None,
              limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
              db: Session = Depends(get_db), _: User = Depends(require("ingestion.read"))):
    q = select(IngestionRun)
    if job_id:
        q = q.where(IngestionRun.job_id == job_id)
    if source_id:
        q = q.join(IngestionJob, IngestionJob.id == IngestionRun.job_id).where(IngestionJob.source_id == source_id)
    if status:
        q = q.where(IngestionRun.status == status)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    items = db.scalars(q.order_by(IngestionRun.queued_at.desc()).limit(limit).offset(offset)).all()
    return Page(items=[_run_out(db, r) for r in items], total=total, limit=limit, offset=offset)


@router.get("/ingestion-runs/{run_id}", response_model=IngestionRunDetail)
def get_run(run_id: str, db: Session = Depends(get_db), _: User = Depends(require("ingestion.read"))):
    return _run_out(db, ing.get_run(db, run_id), IngestionRunDetail)


@router.post("/ingestion-runs/{run_id}/retry", response_model=IngestionRunOut, status_code=202)
def retry_run(run_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    return _run_out(db, ing.retry(db, user, ing.get_run(db, run_id)))


@router.post("/ingestion-runs/{run_id}/cancel", response_model=IngestionRunOut)
def cancel_run(run_id: str, db: Session = Depends(get_db), user: User = Depends(require("ingestion.run"))):
    return _run_out(db, ing.cancel(db, user, ing.get_run(db, run_id)))


@router.get("/ingestion-runs/{run_id}/quarantine", summary="Records set aside by this run")
def quarantine(run_id: str, limit: int = Query(50, ge=1, le=500), db: Session = Depends(get_db),
               _: User = Depends(require("ingestion.read"))):
    run = ing.get_run(db, run_id)
    if not run.quarantine_location:
        return {"location": None, "count": 0, "rows": []}
    lines = get_storage().get_bytes(run.quarantine_location).decode("utf-8").splitlines()[:limit]
    return {"location": run.quarantine_location, "count": run.records_quarantined, "rows": [json.loads(x) for x in lines]}
