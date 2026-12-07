"""Scheduler (Celery beat → every 60 s): starts the ingestion jobs that are due, then runs the pipeline automation pass.

A job is due when it is active, its source is active and `next_run_at` has passed. The next time is set when the
run is queued (start of the interval), so a slow run does not shift the schedule. A job with a run still queued or
running is skipped until that run finishes.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from app.core.errors import OrbitError
from app.core.logging import log_event
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models import DataSource, IngestionJob

logger = logging.getLogger("orbit.scheduler")


def due_jobs(db, now) -> list[IngestionJob]:
    return list(db.scalars(select(IngestionJob).where(
        IngestionJob.mode.in_(("scheduled", "incremental")), IngestionJob.schedule_interval_minutes.is_not(None),
        IngestionJob.status == "active", IngestionJob.next_run_at <= now)))


def tick() -> dict:
    from app.services.ingestion import enqueue_run
    from app.worker.dispatch import dispatch

    now = utcnow()
    started: list[str] = []
    with SessionLocal() as db:
        for job in due_jobs(db, now):
            src = db.get(DataSource, job.source_id)
            if src is None or src.status != "active":
                continue
            try:
                run = enqueue_run(db, job, user_id=None, trigger="schedule")
            except OrbitError:
                continue  # the previous run is still queued or running
            job.next_run_at = now + timedelta(minutes=job.schedule_interval_minutes)
            db.commit()
            started.append(run.id)
    for run_id in started:
        dispatch("ingestion", run_id)
    if started:
        log_event(logger, logging.INFO, "scheduler.started", runs=len(started))
    # pipelines: schedules, new-data triggers, due retries, queued triggers, backfills, SLA checks
    from app.services import automation

    with SessionLocal() as db:
        pipelines = automation.tick(db, now)
    # analysts' scheduled reports and data alerts
    from app.services import subscriptions

    with SessionLocal() as db:
        reports = subscriptions.tick(db, now)
    return {"started": len(started), "pipelines": pipelines, "reports": reports}
