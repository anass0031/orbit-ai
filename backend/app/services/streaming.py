"""Kafka streaming: cluster and topics, the stream tick, throughput / lag metrics, streaming jobs, demo producer.

- The *platform broker* is `ORBIT_KAFKA_BOOTSTRAP`. Topic administration and topic metrics use that broker;
  a Kafka source may point to any broker.
- The stream tick (Celery beat, every 10 s) samples offsets into `stream_metrics` and starts a micro-batch for each
  streaming job whose batch interval has elapsed AND that has lag — an idle stream creates no empty runs.
- Every rate shown is a difference of sampled offsets divided by the elapsed time. Nothing is estimated.
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from app.connectors.base import ConnectorError
from app.connectors.kafka import TOPIC_NAME, KafkaConnector, _kafka, decode_value
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, OrbitError, ValidationFailed
from app.core.logging import log_event
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models import DataSource, IngestionJob, IngestionRun, SourceObject, StreamMetric, User
from app.services.audit import audit
from app.services.runs import aware

logger = logging.getLogger("orbit.streaming")

SAMPLE_RETENTION = timedelta(hours=24)
RATE_SPAN = timedelta(minutes=5)  # "current" rates are averaged over the last 5 minutes
SAMPLER_STALE_S = 60  # no sample for this long → the tick (Celery beat) is not running
WINDOWS: dict[str, tuple[timedelta, timedelta]] = {
    "15m": (timedelta(minutes=15), timedelta(seconds=30)),
    "1h": (timedelta(hours=1), timedelta(minutes=2)),
    "24h": (timedelta(hours=24), timedelta(hours=1)),
}
DEMO_TOPIC = "orbit.demo.order_events"
REGIONS = ["Europe", "North America", "APAC", "LATAM"]  # = shop.customers.region for customer_id % 4


def platform() -> KafkaConnector:
    return KafkaConnector({})


def _same_cluster(src: DataSource) -> bool:
    return KafkaConnector(src.config or {}).bootstrap() == platform().bootstrap()


def failure_streak(db: Session, job_id: str, scan: int = 10) -> int:
    statuses = db.scalars(select(IngestionRun.status).where(IngestionRun.job_id == job_id,
                                                            IngestionRun.status.in_(("succeeded", "failed")))
                          .order_by(IngestionRun.queued_at.desc()).limit(scan)).all()
    streak = 0
    for st in statuses:
        if st != "failed":
            break
        streak += 1
    return streak


# ── cluster & topics ──────────────────────────────────────────────────────
def _describe_configs(k: KafkaConnector, restype: str, name: str, keys: tuple[str, ...]) -> dict:
    ck = _kafka()
    res = ck.admin.ConfigResource(getattr(ck.admin.ResourceType, restype), name)
    admin = k.admin()  # keep a reference: the client must outlive its futures
    try:
        entries = admin.describe_configs([res], request_timeout=8)[res].result(timeout=10)
    except Exception:  # noqa: BLE001 - configs are informational
        return {}
    return {key: entries[key].value for key in keys if key in entries}


def cluster_overview() -> dict:
    k = platform()
    try:
        md = k._metadata(timeout=4)
    except ConnectorError as exc:
        return {"reachable": False, "bootstrap": k.bootstrap(), "error": str(exc)}
    topics = [t for t in md.topics.values() if not t.topic.startswith("__")]
    parts = [p for t in topics for p in t.partitions.values()]
    offline = sum(1 for p in parts if p.leader < 0 or (p.error is not None and p.error.code() != 0))
    under = sum(1 for p in parts if len(p.isrs) < len(p.replicas))
    settings = {}
    if md.brokers:
        settings = _describe_configs(k, "BROKER", str(next(iter(md.brokers))), (
            "auto.create.topics.enable", "num.partitions", "log.retention.hours", "process.roles"))
    return {
        "reachable": True, "bootstrap": k.bootstrap(), "cluster_id": md.cluster_id, "controller_id": md.controller_id,
        "brokers": [{"id": b.id, "host": b.host, "port": b.port} for b in md.brokers.values()],
        "topics": len(topics), "partitions": len(parts), "offline_partitions": offline,
        "under_replicated_partitions": under, "settings": settings,
        "health": "healthy" if not offline and not under else "degraded",
    }


def _topic_rates(db: Session, since) -> dict[str, float | None]:
    """Messages / s produced per topic over the last RATE_SPAN (first vs last sample in the span)."""
    rows = db.execute(select(StreamMetric.topic, StreamMetric.ts, StreamMetric.end_offset)
                      .where(StreamMetric.job_id.is_(None), StreamMetric.ts >= since).order_by(StreamMetric.ts)).all()
    first: dict[str, tuple] = {}
    last: dict[str, tuple] = {}
    for topic, ts, end in rows:
        first.setdefault(topic, (aware(ts), end))
        last[topic] = (aware(ts), end)
    out = {}
    for topic, (t0, e0) in first.items():
        t1, e1 = last[topic]
        dt = (t1 - t0).total_seconds()
        out[topic] = round(max(0, e1 - e0) / dt, 2) if dt > 0 else None
    return out


def _streaming_jobs(db: Session) -> list[tuple[IngestionJob, DataSource, SourceObject | None]]:
    rows = db.execute(select(IngestionJob, DataSource).join(DataSource, DataSource.id == IngestionJob.source_id)
                      .where(IngestionJob.mode == "streaming").order_by(IngestionJob.created_at.desc())).all()
    return [(j, s, db.get(SourceObject, j.source_object_id) if j.source_object_id else None) for j, s in rows]


def list_topics(db: Session) -> dict:
    k = platform()
    md = k._metadata(timeout=6)
    names = sorted(t for t in md.topics if not t.startswith("__"))
    c = k.consumer("orbit-offset-probe")
    try:
        marks = {t: k.watermarks(t, sorted(md.topics[t].partitions), c) for t in names}
    finally:
        c.close()
    rates = _topic_rates(db, utcnow() - RATE_SPAN)
    readers: dict[str, list[dict]] = {}
    for job, src, obj in _streaming_jobs(db):
        if obj and _same_cluster(src):
            readers.setdefault(obj.name, []).append({"id": job.id, "name": job.name, "status": job.status})
    out = []
    for t in names:
        parts = list(md.topics[t].partitions.values())
        offline = [p.id for p in parts if p.leader < 0 or (p.error is not None and p.error.code() != 0)]
        m = marks[t]
        out.append({
            "name": t, "partitions": len(parts), "replication_factor": max((len(p.replicas) for p in parts), default=0),
            "end_offset": sum(hi for _, hi in m.values()), "retained": sum(hi - lo for lo, hi in m.values()),
            "messages_per_s": rates.get(t), "jobs": readers.get(t, []),
            "health": "degraded" if offline else "healthy",
            "health_reason": f"partition(s) without leader: {offline}" if offline else None,
        })
    return {"bootstrap": k.bootstrap(), "items": out}


def create_topic(db: Session, user: User, *, name: str, partitions: int, retention_hours: int) -> dict:
    errors = []
    if not TOPIC_NAME.match(name or ""):
        errors.append({"field": "name", "message": "1–249 characters: letters, digits, '.', '_' or '-'"})
    elif name.startswith("__"):
        errors.append({"field": "name", "message": "names starting with '__' are reserved for Kafka"})
    if not 1 <= partitions <= 64:
        errors.append({"field": "partitions", "message": "between 1 and 64"})
    if not 1 <= retention_hours <= 720:
        errors.append({"field": "retention_hours", "message": "between 1 and 720 hours"})
    if errors:
        raise ValidationFailed("Invalid topic settings", details=errors)
    k = platform()
    md = k._metadata()
    if name in md.topics:
        raise Conflict(f"Topic '{name}' already exists", details=[{"field": "name", "message": "already exists"}])
    ck = _kafka()
    replication = min(3, max(1, len(md.brokers)))
    nt = ck.admin.NewTopic(name, num_partitions=partitions, replication_factor=replication,
                           config={"retention.ms": str(retention_hours * 3600 * 1000)})
    admin = k.admin()
    try:
        admin.create_topics([nt], operation_timeout=10, request_timeout=15)[name].result(timeout=20)
    except ck.KafkaException as exc:
        err = exc.args[0] if exc.args else exc
        if getattr(err, "code", lambda: None)() == ck.KafkaError.TOPIC_ALREADY_EXISTS:
            raise Conflict(f"Topic '{name}' already exists") from exc
        raise ValidationFailed(f"Kafka refused the topic: {getattr(err, 'str', lambda: str(err))()}") from exc
    audit(db, actor=user, action="streaming.topic_create", resource_type="topic", resource_id=name,
          details={"partitions": partitions, "replication_factor": replication, "retention_hours": retention_hours})
    return {"name": name, "partitions": partitions, "replication_factor": replication, "retention_hours": retention_hours}


def _group_offsets_on_topic(k: KafkaConnector, topic: str, limit: int = 50) -> list[dict]:
    """Every consumer group (not only ORBIT's) that has committed offsets on `topic`."""
    ck = _kafka()
    admin = k.admin()
    try:
        groups = admin.list_consumer_groups(request_timeout=8).result(timeout=10).valid
    except Exception:  # noqa: BLE001
        return []
    out = []
    for g in groups[:limit]:
        try:
            fut = admin.list_consumer_group_offsets([ck.ConsumerGroupTopicPartitions(g.group_id)], request_timeout=8)
            res = fut[g.group_id].result(timeout=10)
        except Exception:  # noqa: BLE001
            continue
        offs = {tp.partition: tp.offset for tp in res.topic_partitions if tp.topic == topic and tp.offset >= 0}
        if offs:
            out.append({"group_id": g.group_id, "state": str(getattr(g, "state", "")).split(".")[-1].lower(), "offsets": offs})
    return out


def topic_detail(db: Session, name: str) -> dict:
    k = platform()
    md = k._metadata()
    tm = md.topics.get(name)
    if tm is None or name.startswith("__"):
        raise NotFound(f"Topic '{name}' not found")
    parts = sorted(tm.partitions)
    marks = k.watermarks(name, parts)
    partitions = [{"id": p, "leader": tm.partitions[p].leader, "replicas": list(tm.partitions[p].replicas),
                   "isr": list(tm.partitions[p].isrs), "low": marks[p][0], "high": marks[p][1],
                   "retained": marks[p][1] - marks[p][0]} for p in parts]
    groups = []
    for g in _group_offsets_on_topic(k, name):
        lag = {p: max(0, marks[p][1] - max(off, marks[p][0])) for p, off in g["offsets"].items() if p in marks}
        groups.append({**g, "offsets": [{"partition": p, "committed": off, "lag": lag.get(p)} for p, off in sorted(g["offsets"].items())],
                       "lag": sum(lag.values())})
    jobs = [{"id": j.id, "name": j.name, "status": j.status, "consumer_group": (j.config or {}).get("consumer_group")}
            for j, s, o in _streaming_jobs(db) if o and o.name == name and _same_cluster(s)]
    cfg = _describe_configs(k, "TOPIC", name, ("retention.ms", "cleanup.policy", "retention.bytes", "max.message.bytes"))
    return {"name": name, "partitions": partitions, "end_offset": sum(p["high"] for p in partitions),
            "retained": sum(p["retained"] for p in partitions), "config": cfg, "groups": groups, "jobs": jobs,
            "messages_per_s": _topic_rates(db, utcnow() - RATE_SPAN).get(name)}


def topic_messages(name: str, limit: int = 20) -> list[dict]:
    out = []
    for m in platform().peek(name, n=limit):
        raw = m.value()
        rec, reason = decode_value(raw, "json")
        ts_type, ts = m.timestamp()
        key = m.key()
        out.append({"partition": m.partition(), "offset": m.offset(), "timestamp_ms": ts if ts_type else None,
                    "key": key.decode("utf-8", "replace") if isinstance(key, bytes) else key,
                    "value": raw.decode("utf-8", "replace")[:2000] if isinstance(raw, bytes) else None,
                    "valid_json": rec is not None, "problem": reason})
    out.sort(key=lambda r: (r["timestamp_ms"] or 0, r["offset"]), reverse=True)
    return out[:limit]


# ── stream tick ───────────────────────────────────────────────────────────
def _sample_platform(db: Session, now) -> int:
    k = platform()
    md = k._metadata(timeout=4)
    names = [t for t in md.topics if not t.startswith("__")]
    c = k.consumer("orbit-offset-probe")
    try:
        for t in names:
            marks = k.watermarks(t, sorted(md.topics[t].partitions), c)
            db.add(StreamMetric(ts=now, topic=t, partitions=len(marks), end_offset=sum(hi for _, hi in marks.values()),
                                retained=sum(hi - lo for lo, hi in marks.values())))
    finally:
        c.close()
    return len(names)


def tick() -> dict:
    """Sample offsets, then start the micro-batches that are due and have something to read."""
    from app.services.ingestion import enqueue_run
    from app.services.sources import connector_for
    from app.worker.dispatch import dispatch

    now = utcnow()
    started: list[str] = []
    sampled = 0
    with SessionLocal() as db:
        try:
            sampled = _sample_platform(db, now)
        except ConnectorError as exc:
            log_event(logger, logging.WARNING, "stream.sample_failed", error=str(exc))
        jobs = db.scalars(select(IngestionJob).where(IngestionJob.mode == "streaming", IngestionJob.status == "active")).all()
        for job in jobs:
            src = db.get(DataSource, job.source_id)
            obj = db.get(SourceObject, job.source_object_id) if job.source_object_id else None
            cfg = job.config or {}
            if src is None or obj is None or not cfg.get("consumer_group"):
                continue
            try:
                off = connector_for(src).group_offsets(obj.name, cfg["consumer_group"])
            except Exception as exc:  # noqa: BLE001 - one broken source must not stop the others
                log_event(logger, logging.WARNING, "stream.lag_failed", job_id=job.id, error=str(exc))
                continue
            db.add(StreamMetric(ts=now, topic=obj.name, job_id=job.id, partitions=len(off["partitions"]),
                                end_offset=off["end_offset"], committed_offset=off["committed_total"], lag=off["lag"]))
            if src.status != "active" or off["lag"] == 0:
                continue
            if job.next_run_at is not None and aware(job.next_run_at) > now:
                continue
            try:
                run = enqueue_run(db, job, user_id=None, trigger="stream")
            except OrbitError:
                continue  # a batch is still queued or running
            interval = int(cfg.get("batch_interval_seconds") or 30)
            streak = failure_streak(db, job.id)
            # a failing stream backs off exponentially (×2 per consecutive failure, at most 1 h)
            job.next_run_at = now + timedelta(seconds=min(3600, interval * (2 ** min(streak, 7))))
            started.append(run.id)
        db.execute(delete(StreamMetric).where(StreamMetric.ts < now - SAMPLE_RETENTION))
        db.commit()
    for rid in started:
        dispatch("ingestion", rid)
    if started:
        log_event(logger, logging.INFO, "stream.batches_started", runs=len(started))
    return {"sampled_topics": sampled, "jobs": len(jobs), "started": len(started)}


# ── metrics ───────────────────────────────────────────────────────────────
def metrics(db: Session, window: str = "1h") -> dict:
    """Throughput (produced / consumed messages per second) and lag over a time window, from offset samples."""
    if window not in WINDOWS:
        raise ValidationFailed(f"window must be one of {', '.join(WINDOWS)}")
    span, width = WINDOWS[window]
    now = utcnow()
    w = width.total_seconds()
    first_start = (int((now - span).timestamp() // w) + 1) * w
    n_buckets = int(span.total_seconds() // w)
    starts = [first_start + i * w for i in range(n_buckets)]
    produced = [0] * n_buckets
    consumed = [0] * n_buckets
    lag_by_job: list[dict[str, int]] = [dict() for _ in range(n_buckets)]

    def idx(ts) -> int | None:
        i = int((aware(ts).timestamp() - first_start) // w)
        return i if 0 <= i < n_buckets else None

    since = now - span - width
    prev: dict[str, int] = {}
    for topic, ts, end in db.execute(select(StreamMetric.topic, StreamMetric.ts, StreamMetric.end_offset)
                                     .where(StreamMetric.job_id.is_(None), StreamMetric.ts >= since)
                                     .order_by(StreamMetric.topic, StreamMetric.ts)).all():
        if topic in prev and end >= prev[topic] and (i := idx(ts)) is not None:
            produced[i] += end - prev[topic]
        prev[topic] = end
    job_ids = [j.id for j, _, _ in _streaming_jobs(db)]
    job_rows = db.execute(select(StreamMetric.job_id, StreamMetric.ts, StreamMetric.committed_offset, StreamMetric.lag)
                          .where(StreamMetric.job_id.in_(job_ids), StreamMetric.ts >= since)
                          .order_by(StreamMetric.job_id, StreamMetric.ts)).all() if job_ids else []
    prev = {}
    latest_lag: dict[str, tuple] = {}
    for jid, ts, committed, lag in job_rows:
        i = idx(ts)
        if jid in prev and committed is not None and committed >= prev[jid] and i is not None:
            consumed[i] += committed - prev[jid]
        if committed is not None:
            prev[jid] = committed
        if i is not None and lag is not None:
            lag_by_job[i][jid] = lag  # rows are time-ordered: the last sample in the bucket wins
        latest_lag[jid] = (aware(ts), lag)

    buckets = []
    now_s = now.timestamp()
    for i, st in enumerate(starts):
        elapsed = max(1.0, min(w, now_s - st))  # the current bucket is still filling: divide by the elapsed time
        buckets.append({"start": datetime.fromtimestamp(st, tz=UTC), "produced": produced[i], "consumed": consumed[i],
                        "produced_per_s": round(produced[i] / elapsed, 2), "consumed_per_s": round(consumed[i] / elapsed, 2),
                        "lag": sum(lag_by_job[i].values()) if lag_by_job[i] else None})
    last_sample = db.scalar(select(func.max(StreamMetric.ts)))
    first_c: dict[str, tuple] = {}
    last_c: dict[str, tuple] = {}
    for jid, ts, committed in (db.execute(select(StreamMetric.job_id, StreamMetric.ts, StreamMetric.committed_offset)
                                          .where(StreamMetric.job_id.in_(job_ids), StreamMetric.ts >= now - RATE_SPAN)
                                          .order_by(StreamMetric.ts)).all() if job_ids else []):
        if committed is None:
            continue
        first_c.setdefault(jid, (aware(ts), committed))
        last_c[jid] = (aware(ts), committed)
    consume_rate = 0.0
    for jid, (t0, c0) in first_c.items():
        t1, c1 = last_c[jid]
        if (t1 - t0).total_seconds() > 0:
            consume_rate += max(0, c1 - c0) / (t1 - t0).total_seconds()
    topic_rates = _topic_rates(db, now - RATE_SPAN)
    sampler_age = (now - aware(last_sample)).total_seconds() if last_sample else None
    return {
        "window": window, "bucket_seconds": int(w), "buckets": buckets,
        "current": {
            "produced_per_s": round(sum(v for v in topic_rates.values() if v), 2) if topic_rates else None,
            "consumed_per_s": round(consume_rate, 2) if first_c else None,
            "total_lag": sum(lag for _, lag in latest_lag.values() if lag is not None) if latest_lag else None,
            "rate_span_seconds": int(RATE_SPAN.total_seconds()),
        },
        "totals": {"produced": sum(produced), "consumed": sum(consumed)},
        "sampler": {"last_sample_at": aware(last_sample), "age_seconds": round(sampler_age) if sampler_age is not None else None,
                    "running": sampler_age is not None and sampler_age <= SAMPLER_STALE_S},
    }


# ── streaming jobs ────────────────────────────────────────────────────────
def jobs_overview(db: Session) -> list[dict]:
    hour_ago = utcnow() - timedelta(hours=1)
    out = []
    for job, src, obj in _streaming_jobs(db):
        cfg = job.config or {}
        sample = db.scalar(select(StreamMetric).where(StreamMetric.job_id == job.id).order_by(StreamMetric.ts.desc()).limit(1))
        last = db.scalar(select(IngestionRun).where(IngestionRun.job_id == job.id).order_by(IngestionRun.queued_at.desc()).limit(1))
        stats = db.execute(select(func.count(), func.coalesce(func.sum(IngestionRun.records_out), 0),
                                  func.coalesce(func.sum(IngestionRun.records_quarantined), 0),
                                  func.sum(case((IngestionRun.status == "failed", 1), else_=0)))
                           .where(IngestionRun.job_id == job.id, IngestionRun.queued_at >= hour_ago)).one()
        out.append({
            "id": job.id, "name": job.name, "status": job.status, "source": {"id": src.id, "name": src.name, "status": src.status},
            "topic": obj.name if obj else None, "consumer_group": cfg.get("consumer_group"),
            "batch_interval_seconds": cfg.get("batch_interval_seconds"), "max_batch_messages": cfg.get("max_batch_messages"),
            "destination": f"bronze.{job.destination_name}", "destination_dataset_id": job.destination_dataset_id,
            "position": job.watermark_value, "next_batch_at": aware(job.next_run_at),
            "lag": sample.lag if sample else None, "lag_sampled_at": aware(sample.ts) if sample else None,
            "last_run": {"id": last.id, "status": last.status, "records_out": last.records_out, "finished_at": aware(last.finished_at),
                         "queued_at": aware(last.queued_at), "error_message": last.error_message} if last else None,
            "last_hour": {"batches": stats[0], "records": int(stats[1] or 0), "quarantined": int(stats[2] or 0),
                          "failed": int(stats[3] or 0)},
        })
    return out


def update_job(db: Session, user: User, job: IngestionJob, changes: dict) -> IngestionJob:
    if job.mode != "streaming":
        raise ValidationFailed("Only streaming jobs have stream settings")
    cfg = dict(job.config or {})
    if changes.get("batch_interval_seconds") is not None:
        cfg["batch_interval_seconds"] = changes["batch_interval_seconds"]
    if "max_batch_messages" in changes:
        cfg["max_batch_messages"] = changes["max_batch_messages"]
    job.config = cfg
    audit(db, actor=user, action="ingestion_job.stream_settings", resource_type="ingestion_job", resource_id=job.id, details=changes)
    return job


# ── demo producer ─────────────────────────────────────────────────────────
class _ProducerState:
    """Shared producer status: in Redis (API and worker are separate processes), or in-process in eager mode."""

    KEY = "orbit:demo_producer"
    _local: dict = {}
    _lock = threading.Lock()

    def _redis(self):
        if get_settings().tasks_eager:
            return None
        import redis

        return redis.Redis.from_url(get_settings().redis_url, socket_timeout=3)

    def get(self) -> dict | None:
        r = self._redis()
        if r is None:
            with self._lock:
                return dict(self._local) or None
        raw = r.get(self.KEY)
        return json.loads(raw) if raw else None

    def set(self, state: dict) -> None:
        r = self._redis()
        if r is None:
            with self._lock:
                self._local.clear()
                self._local.update(state)
            return
        r.set(self.KEY, json.dumps(state, default=str), ex=24 * 3600)

    def update(self, **fields) -> dict:
        st = self.get() or {}
        st.update(fields)
        self.set(st)
        return st


producer_state = _ProducerState()
HEARTBEAT_S = 10


def _running(st: dict | None) -> bool:
    """Alive = started less than 30 s ago (worker picking it up) or reported progress in the last 10 s."""
    if not st or st.get("status") not in ("starting", "running"):
        return False
    last = float(st.get("heartbeat_epoch") or st.get("started_at_epoch") or 0)
    return time.time() - last < (30 if st.get("status") == "starting" else HEARTBEAT_S)


def demo_event(rng: random.Random, malformed: float) -> tuple[bytes, bytes, str]:
    """One order event for a shop customer (ids 1–400 as in the demo database). Returns (key, value, kind)."""
    cid = rng.randint(1, 400)
    ev_type = rng.choices(["order_created", "order_paid", "order_shipped", "order_cancelled"], [50, 30, 15, 5])[0]
    event = {
        "event_id": uuid.uuid4().hex, "event_type": ev_type,
        "occurred_at": utcnow().isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "channel": rng.choice(["web", "mobile", "store"]),
        "order": {"id": rng.randint(100000, 999999), "amount": round(rng.uniform(8, 900), 2),
                  "currency": "EUR" if cid % 4 == 0 else "USD", "items": rng.randint(1, 6)},
        "customer": {"id": cid, "region": REGIONS[cid % 4]},
    }
    key = str(cid).encode()
    roll = rng.random()
    if roll < malformed / 2:
        return key, json.dumps(event).encode()[: rng.randint(10, 60)], "invalid_json"  # truncated payload
    if roll < malformed:
        event["order"]["amount"] = "N/A"  # wrong type → set aside by schema enforcement
        return key, json.dumps(event).encode(), "wrong_type"
    return key, json.dumps(event).encode(), "ok"


def start_demo_producer(db: Session, user: User, *, topic: str, events_per_second: int, duration_seconds: int,
                        malformed_ratio: float) -> dict:
    errors = []
    if not 1 <= events_per_second <= 500:
        errors.append({"field": "events_per_second", "message": "between 1 and 500"})
    if not 1 <= duration_seconds <= 1800:
        errors.append({"field": "duration_seconds", "message": "between 1 and 1,800 seconds"})
    if not 0 <= malformed_ratio <= 0.2:
        errors.append({"field": "malformed_ratio", "message": "between 0 and 0.2"})
    if errors:
        raise ValidationFailed("Invalid producer settings", details=errors)
    if _running(producer_state.get()):
        raise Conflict("The demo producer is already running; stop it first")
    md = platform()._metadata()
    created = False
    if topic not in md.topics:
        if topic != DEMO_TOPIC:
            raise ValidationFailed(f"Topic '{topic}' does not exist; create it first",
                                   details=[{"field": "topic", "message": "unknown topic"}])
        create_topic(db, user, name=DEMO_TOPIC, partitions=3, retention_hours=168)
        created = True
    now = time.time()
    state = {"status": "starting", "topic": topic, "events_per_second": events_per_second, "duration_seconds": duration_seconds,
             "malformed_ratio": malformed_ratio, "started_at_epoch": now, "ends_at_epoch": now + duration_seconds,
             "produced": 0, "malformed": 0, "delivery_errors": 0, "started_by": user.email, "stop": False}
    producer_state.set(state)
    audit(db, actor=user, action="streaming.demo_producer_start", resource_type="topic", resource_id=topic,
          details={"events_per_second": events_per_second, "duration_seconds": duration_seconds,
                   "malformed_ratio": malformed_ratio, "topic_created": created})
    db.commit()
    if get_settings().tasks_eager:
        run_demo_producer(topic, events_per_second, duration_seconds, malformed_ratio)
    else:
        from app.worker.celery_app import celery_app

        celery_app.send_task("orbit.demo_produce", args=[topic, events_per_second, duration_seconds, malformed_ratio])
    return {**(producer_state.get() or state), "topic_created": created}


def stop_demo_producer(db: Session, user: User) -> dict:
    st = producer_state.get()
    if not _running(st):
        raise ValidationFailed("The demo producer is not running")
    audit(db, actor=user, action="streaming.demo_producer_stop", resource_type="topic", resource_id=st.get("topic"))
    return producer_state.update(stop=True)


def producer_status() -> dict:
    st = producer_state.get()
    if not st:
        return {"status": "idle", "default_topic": DEMO_TOPIC}
    if st.get("status") in ("starting", "running") and not _running(st):
        st["status"] = "lost"  # no heartbeat: the worker stopped mid-run
    return {**st, "default_topic": DEMO_TOPIC}


def run_demo_producer(topic: str, events_per_second: int, duration_seconds: int, malformed_ratio: float) -> dict:
    """Produce order events at a steady rate (Celery task `orbit.demo_produce`)."""
    ck = _kafka()
    p = ck.Producer({**platform().client_conf(), "linger.ms": 20, "acks": "all", "enable.idempotence": True})
    counts = {"produced": 0, "malformed": 0, "delivery_errors": 0}

    def delivered(err, _msg):
        if err is not None:
            counts["delivery_errors"] += 1

    rng = random.Random()
    t0 = time.monotonic()
    end = t0 + duration_seconds
    owed = 0.0
    last_report = t0
    producer_state.update(status="running", heartbeat_epoch=time.time())
    status = "finished"
    try:
        while time.monotonic() < end:
            time.sleep(0.1)
            owed += events_per_second * 0.1
            while owed >= 1:
                owed -= 1
                key, value, kind = demo_event(rng, malformed_ratio)
                p.produce(topic, value=value, key=key, on_delivery=delivered)
                counts["produced"] += 1
                counts["malformed"] += kind != "ok"
            p.poll(0)
            if time.monotonic() - last_report >= 1:
                last_report = time.monotonic()
                if producer_state.update(**counts, heartbeat_epoch=time.time()).get("stop"):
                    status = "stopped"
                    break
    except Exception as exc:  # noqa: BLE001 - reported in the producer status
        status = "failed"
        producer_state.update(error=str(exc))
    finally:
        p.flush(10)
        producer_state.update(**counts, status=status, finished_at_epoch=time.time())
    log_event(logger, logging.INFO, "stream.demo_producer_done", topic=topic, status=status, **counts)
    return counts
