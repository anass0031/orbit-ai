"""Kafka streaming: cluster, topics, throughput / lag metrics, streaming jobs and the demo producer."""
from contextlib import contextmanager

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require
from app.connectors.base import ConnectorError, DataError
from app.core.errors import NotFound, ServiceUnavailable
from app.db.session import get_db
from app.models import User
from app.schemas.sources import ProducerStart, TopicCreate
from app.services import streaming as svc

router = APIRouter(prefix="/streaming", tags=["streaming"])


@contextmanager
def broker():
    """Broker problems become a clear 503 (or 404) instead of a stack trace."""
    try:
        yield
    except DataError as exc:
        raise NotFound(str(exc)) from exc
    except ConnectorError as exc:
        raise ServiceUnavailable(str(exc)) from exc


@router.get("/cluster", summary="Broker, topics and partitions health (never fails: reachable=false + error)")
def cluster(_: User = Depends(require("streaming.read"))):
    return svc.cluster_overview()


@router.get("/topics")
def topics(db: Session = Depends(get_db), _: User = Depends(require("streaming.read"))):
    with broker():
        return svc.list_topics(db)


@router.post("/topics", status_code=201)
def create_topic(body: TopicCreate, db: Session = Depends(get_db), user: User = Depends(require("streaming.write"))):
    with broker():
        out = svc.create_topic(db, user, name=body.name.strip(), partitions=body.partitions, retention_hours=body.retention_hours)
    db.commit()
    return out


@router.get("/topics/{name}", summary="Partitions, offsets, consumer groups and their lag")
def topic(name: str, db: Session = Depends(get_db), _: User = Depends(require("streaming.read"))):
    with broker():
        return svc.topic_detail(db, name)


@router.get("/topics/{name}/messages", summary="Latest messages of a topic")
def messages(name: str, limit: int = Query(20, ge=1, le=100), _: User = Depends(require("streaming.read"))):
    with broker():
        return svc.topic_messages(name, limit)


@router.get("/metrics", summary="Throughput (produced / consumed per second) and lag, from offset samples")
def metrics(window: str = "1h", db: Session = Depends(get_db), _: User = Depends(require("streaming.read"))):
    return svc.metrics(db, window)


@router.get("/jobs", summary="Streaming jobs with their position, lag and last-hour activity")
def jobs(db: Session = Depends(get_db), _: User = Depends(require("ingestion.read"))):
    return svc.jobs_overview(db)


@router.post("/tick", summary="Run one stream tick now (normally Celery beat does it every 10 s)")
def tick(_: User = Depends(require("streaming.write"))):
    return svc.tick()


@router.get("/demo-producer")
def producer(_: User = Depends(require("streaming.read"))):
    return svc.producer_status()


@router.post("/demo-producer", status_code=202, summary="Start producing demo order events into a topic")
def start_producer(body: ProducerStart, db: Session = Depends(get_db), user: User = Depends(require("streaming.write"))):
    with broker():
        return svc.start_demo_producer(db, user, topic=body.topic.strip(), events_per_second=body.events_per_second,
                                       duration_seconds=body.duration_seconds, malformed_ratio=body.malformed_ratio)


@router.post("/demo-producer/stop")
def stop_producer(db: Session = Depends(get_db), user: User = Depends(require("streaming.write"))):
    out = svc.stop_demo_producer(db, user)
    db.commit()
    return out
