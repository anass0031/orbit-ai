"""Week 5: Kafka connector, streaming micro-batches into Bronze, offsets / lag, metrics and the demo producer.

Unit tests (decoding, schema enforcement, validation) always run. The broker tests need the Docker broker:
  docker compose up -d kafka        (host listener localhost:9094 = ORBIT_KAFKA_BOOTSTRAP)
and are skipped when it is not reachable.
"""
import json
import uuid
from datetime import datetime

import pytest

from app.connectors.kafka import KafkaConnector, build_table, coerce, decode_value, flatten, infer_record_schema
from app.core.config import get_settings


def _broker_up() -> bool:
    try:
        from confluent_kafka.admin import AdminClient

        AdminClient({"bootstrap.servers": get_settings().kafka_bootstrap, "socket.timeout.ms": 3000}).list_topics(timeout=4)
        return True
    except Exception:  # noqa: BLE001
        return False


needs_broker = pytest.mark.skipif(not _broker_up(), reason="Kafka broker not reachable (docker compose up -d kafka)")


# ── unit: decoding & schema enforcement ───────────────────────────────────
def test_decode_flatten_and_reasons():
    rec, why = decode_value(b'{"a": 1, "b": {"c": "x", "d": [1, 2]}}')
    assert why is None and rec == {"a": 1, "b_c": "x", "b_d": "[1, 2]"}
    assert decode_value(None)[1].startswith("empty message")
    assert "invalid JSON" in decode_value(b'{"a": 1')[1]
    assert "expected an object" in decode_value(b"[1, 2]")[1]
    assert decode_value(b"\xff\xfe")[1] == "message value is not valid UTF-8"
    assert decode_value(b"plain words", "text") == ({"value": "plain words"}, None)
    assert flatten({"x": {"y": {"z": 1}}}) == {"x_y_z": 1}


def test_coerce_types():
    assert coerce("42", "integer") == 42 and coerce(3.0, "integer") == 3
    assert coerce("1.5", "double") == 1.5 and coerce(2, "double") == 2.0
    assert coerce("true", "boolean") is True and coerce(0, "boolean") is False
    assert coerce("2026-11-01T10:00:00Z", "timestamp") == datetime(2026, 11, 1, 10, 0)
    assert coerce(1_700_000_000_000, "timestamp") == datetime(2023, 11, 14, 22, 13, 20)
    assert coerce(True, "string") == "true" and coerce(7, "string") == "7"
    for v, t in [("N/A", "double"), (True, "integer"), (1.5, "integer"), ("maybe", "boolean"), ("soon", "timestamp")]:
        with pytest.raises(ValueError):
            coerce(v, t)


def _msg(i, record):
    return {"partition": 0, "offset": i, "timestamp": datetime(2026, 11, 1), "key": str(i), "record": record}


def test_majority_inference_and_quarantine_of_wrong_types():
    records = [{"id": i, "amount": float(i) + 0.5, "at": "2026-11-01T10:00:00Z", "ok": True} for i in range(19)]
    records.append({"id": 19, "amount": "N/A", "at": "2026-11-01T10:00:00Z", "ok": True})
    schema = infer_record_schema(records)
    types = {c["name"]: c["type"] for c in schema}
    assert types == {"id": "integer", "amount": "double", "at": "timestamp", "ok": "boolean"}  # 95 % rule, not "string"

    msgs = [_msg(i, r) for i, r in enumerate(records)] + [_msg(20, {"id": 20, "amount": 1, "extra_field": "new"})]
    table, bad, _ = build_table(msgs, schema)
    assert table.num_rows == 20 and len(bad) == 1
    assert bad[0]["row"]["offset"] == 19 and "field 'amount': expected double" in bad[0]["reason"]
    assert str(table.schema.field("amount").type) == "double"
    assert "extra_field" in table.column_names  # additive evolution: new fields kept
    assert table.column_names[-4:] == ["kafka_partition", "kafka_offset", "kafka_timestamp", "kafka_key"]


def test_connector_validation():
    errs = {e["field"] for e in KafkaConnector({"bootstrap_servers": "nohost", "topics": "bad topic!",
                                                "max_batch_messages": 999999}).validate()}
    assert {"bootstrap_servers", "topics", "max_batch_messages"} <= errs
    assert KafkaConnector({}).validate() == []  # empty bootstrap = platform broker
    sasl = KafkaConnector({"security_protocol": "SASL_SSL"}).validate()
    assert {e["field"] for e in sasl} >= {"username", "password"}  # show_if fields become required


def test_topic_api_validation_and_permissions(client, analyst, engineer):
    assert client.post("/api/v1/streaming/topics", headers=analyst, json={"name": "x"}).status_code == 403
    assert client.get("/api/v1/streaming/cluster", headers=analyst).status_code == 200
    r = client.post("/api/v1/streaming/topics", headers=engineer, json={"name": "__internal", "partitions": 0})
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["error"]["details"]}
    assert fields == {"name", "partitions"}
    r = client.post("/api/v1/streaming/demo-producer", headers=engineer, json={"events_per_second": 0})
    assert r.status_code == 422


# ── integration with the broker ───────────────────────────────────────────
def _produce(topic, records, raw=()):
    from confluent_kafka import Producer

    p = Producer({"bootstrap.servers": get_settings().kafka_bootstrap})
    for i, r in enumerate(records):
        p.produce(topic, key=str(i % 7).encode(), value=json.dumps(r).encode())
    for v in raw:
        p.produce(topic, value=v)
    assert p.flush(10) == 0


def _event(i, amount=None):
    return {"event_id": uuid.uuid4().hex, "event_type": "order_created", "occurred_at": "2026-11-01T10:00:00Z",
            "order": {"id": 1000 + i, "amount": amount if amount is not None else 10.0 + i, "items": 1 + i % 3},
            "customer": {"id": 1 + i % 400, "region": "Europe"}}


def _job_view(client, h, job_id):
    return next(j for j in client.get("/api/v1/streaming/jobs", headers=h).json() if j["id"] == job_id)


@pytest.fixture
def stream(client, engineer):
    """A fresh topic with 40 good, 2 non-JSON and 1 wrong-type message, plus an active Kafka source."""
    if not _broker_up():
        pytest.skip("Kafka broker not reachable")
    h = engineer
    topic = f"orbit.test.{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/streaming/topics", headers=h, json={"name": topic, "partitions": 3, "retention_hours": 1})
    assert r.status_code == 201, r.text
    assert client.post("/api/v1/streaming/topics", headers=h, json={"name": topic}).status_code == 409
    _produce(topic, [_event(i) for i in range(40)] + [_event(40, amount="N/A")], raw=[b'{"event_id": "trunc', b"not json"])

    src = client.post("/api/v1/sources", headers=h, json={"name": f"kafka {topic}", "connector_type": "kafka",
                                                          "config": {"topics": topic}}).json()
    t = client.post(f"/api/v1/sources/{src['id']}/test", headers=h).json()
    assert t["ok"], t
    objs = client.post(f"/api/v1/sources/{src['id']}/discover", headers=h).json()
    assert len(objs) == 1 and objs[0]["object_type"] == "topic" and objs[0]["row_estimate"] == 43
    types = {c["name"]: c["type"] for c in objs[0]["schema"]}
    assert types["order_amount"] == "double" and types["customer_id"] == "integer" and types["occurred_at"] == "timestamp"
    assert any("quarantined" in w for w in objs[0]["warnings"])
    assert client.post(f"/api/v1/sources/{src['id']}/activate", headers=h).status_code == 200
    yield {"topic": topic, "source": src, "object": objs[0], "h": h}
    from confluent_kafka.admin import AdminClient

    admin = AdminClient({"bootstrap.servers": get_settings().kafka_bootstrap})
    admin.delete_topics([topic], operation_timeout=10)[topic].result(timeout=15)


@needs_broker
def test_streaming_job_batches_offsets_and_at_least_once(client, stream, monkeypatch):
    h, topic = stream["h"], stream["topic"]
    bad = client.post("/api/v1/ingestion-jobs", headers=h, json={
        "source_id": stream["source"]["id"], "mode": "streaming", "batch_interval_seconds": 2})
    assert bad.status_code == 422  # below the 5 s minimum
    r = client.post("/api/v1/ingestion-jobs", headers=h, json={
        "source_id": stream["source"]["id"], "source_object_id": stream["object"]["id"], "mode": "streaming",
        "destination_name": f"stream_{topic.split('.')[-1]}", "batch_interval_seconds": 5})
    assert r.status_code == 201, r.text
    job = r.json()["job"]
    assert r.json()["run"] is None
    group = job["config"]["consumer_group"]
    assert group.startswith("orbit-") and job["config"]["batch_interval_seconds"] == 5

    # 1st tick: samples offsets (lag 43) and starts a batch — eager tasks run it synchronously
    t = client.post("/api/v1/streaming/tick", headers=h).json()
    assert t["started"] >= 1
    runs = client.get(f"/api/v1/ingestion-runs?job_id={job['id']}", headers=h).json()["items"]
    run = client.get(f"/api/v1/ingestion-runs/{runs[0]['id']}", headers=h).json()
    assert run["status"] == "succeeded", run["logs"][-6:]
    assert run["records_out"] == 40 and run["records_quarantined"] == 3
    assert any(line["msg"].startswith("Kafka offsets committed") for line in run["logs"])
    q = client.get(f"/api/v1/ingestion-runs/{run['id']}/quarantine", headers=h).json()
    reasons = " | ".join(x["reason"] for x in q["rows"])
    assert "invalid JSON" in reasons and "expected double" in reasons

    ds = client.get(f"/api/v1/datasets/{_job_view(client, h, job['id'])['destination_dataset_id']}", headers=h).json()
    cols = {c["name"] for c in ds["schema"]}
    assert ds["row_count"] == 40 and {"kafka_partition", "kafka_offset", "order_amount", "_ingestion_run_id"} <= cols

    # lag is 0 after the commit; the next tick starts nothing (idle streams create no empty runs)
    t = client.post("/api/v1/streaming/tick", headers=h).json()
    view = _job_view(client, h, job["id"])
    assert view["lag"] == 0 and view["last_hour"]["batches"] == 1 and view["last_hour"]["records"] == 40
    assert view["position"] and sum(int(x.split(":")[1]) for x in view["position"].split()) == 43

    # a failed Bronze write must not commit offsets: the same messages are read again (at-least-once)
    _produce(topic, [_event(100 + i) for i in range(10)])
    import app.lakehouse.catalog as catalog

    real = catalog.write_version
    monkeypatch.setattr(catalog, "write_version", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full (simulated)")))
    rr = client.post(f"/api/v1/ingestion-jobs/{job['id']}/run", headers=h).json()
    failed = client.get(f"/api/v1/ingestion-runs/{rr['id']}", headers=h).json()
    assert failed["status"] == "failed" and "disk full" in failed["error_message"]
    client.post("/api/v1/streaming/tick", headers=h)
    assert _job_view(client, h, job["id"])["lag"] == 10  # offsets untouched
    monkeypatch.setattr(catalog, "write_version", real)
    rr = client.post(f"/api/v1/ingestion-jobs/{job['id']}/run", headers=h).json()
    ok = client.get(f"/api/v1/ingestion-runs/{rr['id']}", headers=h).json()
    assert ok["status"] == "succeeded" and ok["records_out"] == 10, ok["logs"][-5:]
    ds = client.get(f"/api/v1/datasets/{ds['id']}", headers=h).json()
    assert ds["row_count"] == 50 and ds["current_version"] == 2  # appended, no duplicates, no loss

    client.post("/api/v1/streaming/tick", headers=h)
    detail = client.get(f"/api/v1/streaming/topics/{topic}", headers=h).json()
    assert detail["end_offset"] == 53 and len(detail["partitions"]) == 3
    g = next(x for x in detail["groups"] if x["group_id"] == group)
    assert g["lag"] == 0
    assert any(j["id"] == job["id"] for j in detail["jobs"])
    msgs = client.get(f"/api/v1/streaming/topics/{topic}/messages?limit=60", headers=h).json()
    assert len(msgs) == 53 and sum(not m["valid_json"] for m in msgs) == 2

    m = client.get("/api/v1/streaming/metrics?window=15m", headers=h).json()
    assert m["totals"]["consumed"] >= 53 - 43 and m["current"]["total_lag"] == 0
    assert m["sampler"]["running"] and len(m["buckets"]) == 30
    topics = client.get("/api/v1/streaming/topics", headers=h).json()["items"]
    assert next(t for t in topics if t["name"] == topic)["retained"] == 53

    # every batch is an ordinary ingestion run (history, logs, retry); the dashboard sees the stream
    assert client.get(f"/api/v1/ingestion-runs?job_id={job['id']}", headers=h).json()["total"] >= 3
    dash = client.get("/api/v1/dashboard", headers=h).json()
    assert dash["ingestion"]["by_mode"]["streaming"]["records"] == 50 and dash["streaming"]["current"]["total_lag"] == 0


@needs_broker
def test_demo_producer(client, stream):
    h, topic = stream["h"], stream["topic"]
    before = client.get(f"/api/v1/streaming/topics/{topic}", headers=h).json()["end_offset"]
    r = client.post("/api/v1/streaming/demo-producer", headers=h, json={
        "topic": topic, "events_per_second": 40, "duration_seconds": 1, "malformed_ratio": 0.1})
    assert r.status_code == 202, r.text
    st = client.get("/api/v1/streaming/demo-producer", headers=h).json()
    assert st["status"] == "finished" and st["produced"] >= 30 and st["delivery_errors"] == 0
    after = client.get(f"/api/v1/streaming/topics/{topic}", headers=h).json()["end_offset"]
    assert after - before == st["produced"]
    missing = client.post("/api/v1/streaming/demo-producer", headers=h, json={"topic": "orbit.does.not.exist"})
    assert missing.status_code == 422
