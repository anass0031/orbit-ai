"""Celery tasks: thin wrappers around service functions (the run state itself lives in PostgreSQL)."""
from app.core.logging import configure_logging
from app.worker.celery_app import celery_app
from app.worker.dispatch import run_handler

configure_logging()


@celery_app.task(name="orbit.execute")
def execute(kind: str, run_id: str, correlation_id: str | None = None) -> str:
    run_handler(kind, run_id, correlation_id)
    return run_id


@celery_app.task(name="orbit.scheduler_tick")
def scheduler_tick() -> dict:
    """Start the scheduled / incremental ingestion jobs whose interval has elapsed."""
    from app.services.scheduler import tick

    return tick()


@celery_app.task(name="orbit.stream_tick")
def stream_tick() -> dict:
    """Sample Kafka offsets (throughput, lag) and start the streaming micro-batches that are due."""
    from app.services.streaming import tick

    return tick()


@celery_app.task(name="orbit.demo_produce")
def demo_produce(topic: str, events_per_second: int, duration_seconds: int, malformed_ratio: float) -> dict:
    from app.services.streaming import run_demo_producer

    return run_demo_producer(topic, events_per_second, duration_seconds, malformed_ratio)
