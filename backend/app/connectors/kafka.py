"""Apache Kafka connector. Topics are the discoverable objects; reads are bounded micro-batches.

Delivery semantics: **at-least-once**.
- A batch starts at the consumer group's committed offsets and stops at the partition end offsets seen when the
  batch starts (it never waits for new data), or after `max_batch_messages` messages.
- Offsets are committed by `ReadResult.ack`, which ingestion calls only after the Bronze version is committed.
  A failed run never acks, so the next batch reads the same messages again.
- A crash between the Bronze commit and the offset commit re-delivers that batch once (duplicates). Every row
  carries `kafka_partition` + `kafka_offset`, so a pipeline can dedupe on them.

Partitions are assigned explicitly (no group rebalancing): one streaming job = one consumer group = one reader at
a time, which the "one queued/running run per job" guard already enforces.
"""
from __future__ import annotations

import json
import re
import time
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd
import pyarrow as pa

from app.connectors.base import ConfigField, Connector, ConnectorError, DataError, DiscoveredObject, ReadResult
from app.connectors.inference import ISO_DATE, coerce_dates, dataframe_to_arrow, infer
from app.core.config import get_settings

META_COLUMNS = ("kafka_partition", "kafka_offset", "kafka_timestamp", "kafka_key")
DISCOVERY_SAMPLE = 200
MAX_VALUE_PREVIEW = 2000
MAJORITY = 0.9  # share of sampled values that must fit a type for discovery to choose it
TOPIC_NAME = re.compile(r"^[A-Za-z0-9._-]{1,249}$")
_INT = re.compile(r"^[+-]?\d+$")
_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
ARROW_TYPES: dict[str, pa.DataType] = {
    "integer": pa.int64(), "double": pa.float64(), "boolean": pa.bool_(), "timestamp": pa.timestamp("us"),
    "date": pa.date32(), "string": pa.string(),
}


def _kafka():
    try:
        import confluent_kafka
        import confluent_kafka.admin  # noqa: F401 - submodule is not loaded by the package import
    except ImportError as exc:  # pragma: no cover - pinned in requirements.txt
        raise ConnectorError("confluent-kafka is not installed", retryable=False) from exc
    return confluent_kafka


def committed_offsets(consumer, partitions: list, attempts: int = 5) -> dict[int, int]:
    """Committed offsets of the consumer's group, retrying transient coordinator errors.

    On a freshly started broker (or the first use of a group) Kafka answers NOT_COORDINATOR /
    COORDINATOR_LOAD_IN_PROGRESS while it sets up its internal offsets topic: retry a few times before failing.
    """
    ck = _kafka()
    # librdkafka flags these as non-retriable, but they only last while the coordinator starts (~1 s, measured)
    transient = {ck.KafkaError.NOT_COORDINATOR, ck.KafkaError.COORDINATOR_LOAD_IN_PROGRESS,
                 ck.KafkaError.COORDINATOR_NOT_AVAILABLE}
    for attempt in range(attempts):
        try:
            return {tp.partition: tp.offset for tp in consumer.committed(partitions, timeout=10)}
        except ck.KafkaException as exc:
            err = exc.args[0] if exc.args else None
            retry = err is not None and (err.code() in transient or err.retriable())
            if attempt == attempts - 1 or not retry:
                raise
            time.sleep(0.5 * (attempt + 1))
    return {}


# ── value decoding & schema enforcement ───────────────────────────────────
def flatten(obj: dict, prefix: str = "") -> dict:
    """Nested objects become `parent_child` columns (same convention as the REST connector); arrays become JSON text."""
    out: dict[str, Any] = {}
    for k, v in obj.items():
        key = f"{prefix}_{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(flatten(v, key))
        elif isinstance(v, list):
            out[key] = json.dumps(v, default=str)
        else:
            out[key] = v
    return out


def decode_value(raw: bytes | None, value_format: str = "json") -> tuple[dict | None, str | None]:
    """→ (record, None) or (None, reason it cannot be ingested)."""
    if raw is None:
        return None, "empty message value (tombstone)"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "message value is not valid UTF-8"
    if value_format == "text":
        return {"value": text}, None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON ({exc.msg} at position {exc.pos})"
    if not isinstance(obj, dict):
        return None, f"JSON value is {type(obj).__name__}, expected an object"
    return flatten(obj), None


def _to_utc_naive(d: datetime) -> datetime:
    return d.astimezone(UTC).replace(tzinfo=None) if d.tzinfo else d


def coerce(value: Any, type_name: str) -> Any:
    """Convert a JSON value to the column type of the discovered schema. Raises ValueError when impossible."""
    if value is None:
        return None
    if type_name == "integer":
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and _INT.match(value.strip()):
            return int(value.strip())
        raise ValueError
    if type_name == "double":
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and _NUM.match(value.strip()):
            return float(value.strip())
        raise ValueError
    if type_name == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError
    if type_name == "timestamp":
        if isinstance(value, str):
            return _to_utc_naive(datetime.fromisoformat(value.strip()))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            secs = value / 1000 if abs(value) > 1e11 else value  # epoch milliseconds or seconds
            return datetime.fromtimestamp(secs, tz=UTC).replace(tzinfo=None)
        raise ValueError
    if type_name == "date":
        if isinstance(value, str):
            return date.fromisoformat(value.strip()[:10])
        raise ValueError
    if type_name == "string":
        if isinstance(value, bool):
            return "true" if value else "false"
        return value if isinstance(value, str) else str(value)
    return value  # unknown / null type in discovery: inferred from the batch


def infer_record_schema(records: list[dict]) -> list[dict]:
    """Column types for a stream sample by majority vote over native JSON types.

    One malformed message in the sample must not turn a numeric field into text: a type is chosen when at least
    90 % of the non-null values fit it; the minority is quarantined on ingestion (and reported by discovery).
    """
    order: list[str] = []
    seen: set[str] = set()
    for r in records:
        for k in r:
            if k not in seen:
                seen.add(k)
                order.append(k)
    out = []
    for name in order:
        vals = [r[name] for r in records if r.get(name) is not None]
        n = len(vals)
        if not n:
            out.append({"name": name, "type": "null", "nullable": True})
            continue
        bools = sum(isinstance(v, bool) for v in vals)
        ints = sum(isinstance(v, int) and not isinstance(v, bool) for v in vals)
        floats = sum(isinstance(v, float) for v in vals)
        strs = [v for v in vals if isinstance(v, str)]
        dates = sum(bool(ISO_DATE.match(v)) for v in strs)
        if bools / n >= MAJORITY:
            t = "boolean"
        elif ints / n >= MAJORITY:
            t = "integer"
        elif (ints + floats) / n >= MAJORITY:
            t = "double"
        elif strs and dates / n >= MAJORITY:
            t = "timestamp" if any(len(v) > 10 for v in strs if ISO_DATE.match(v)) else "date"
        else:
            t = "string"
        out.append({"name": name, "type": t, "nullable": n < len(records)})
    return out


def _describe(v: Any) -> str:
    text = json.dumps(v, default=str)
    return text if len(text) <= 60 else text[:57] + "…"


def build_table(messages: list[dict], schema: list[dict] | None) -> tuple[pa.Table, list[dict], list[str]]:
    """Messages `{partition, offset, timestamp, key, record}` → Arrow table typed by `schema`.

    Records whose values cannot be converted to the discovered column types are returned as quarantined rows
    (with the reason) instead of silently becoming NULL. Fields absent from the schema are kept (additive evolution).
    """
    typed = {c["name"]: c["type"] for c in (schema or []) if c["name"] not in META_COLUMNS and c["type"] in ARROW_TYPES}
    rows: list[dict] = []
    meta: list[dict] = []
    quarantined: list[dict] = []
    notes: list[str] = []
    collisions: set[str] = set()
    for m in messages:
        rec = dict(m["record"])
        problems = []
        for name, t in typed.items():
            if name in rec:
                try:
                    rec[name] = coerce(rec[name], t)
                except (ValueError, TypeError, OverflowError):
                    problems.append(f"field '{name}': expected {t}, got {_describe(rec[name])}")
        if problems:
            quarantined.append({"row": {"partition": m["partition"], "offset": m["offset"], "key": m["key"], "value": m["record"]},
                                "reason": "; ".join(problems)})
            continue
        collisions |= {c for c in META_COLUMNS if c in rec}
        rows.append(rec)
        meta.append(m)
    if collisions:
        notes.append(f"Message field(s) {', '.join(sorted(collisions))} clash with Kafka metadata columns; the metadata value is kept")

    order: list[str] = [c["name"] for c in (schema or []) if c["name"] not in META_COLUMNS]
    seen = set(order)
    for r in rows:
        for k in r:
            if k not in seen and k not in META_COLUMNS:
                seen.add(k)
                order.append(k)
    arrays: dict[str, pa.Array] = {}
    untyped = [n for n in order if n not in typed]
    for name in order:
        if name in typed:
            arrays[name] = pa.array([r.get(name) for r in rows], type=ARROW_TYPES[typed[name]])
    if untyped:
        df = pd.DataFrame({n: [r.get(n) for r in rows] for n in untyped}, dtype=object)
        coerce_dates(df)
        inferred = dataframe_to_arrow(df)
        for n in untyped:
            arrays[n] = inferred.column(n)
    arrays["kafka_partition"] = pa.array([m["partition"] for m in meta], type=pa.int64())
    arrays["kafka_offset"] = pa.array([m["offset"] for m in meta], type=pa.int64())
    arrays["kafka_timestamp"] = pa.array([m["timestamp"] for m in meta], type=pa.timestamp("us"))
    arrays["kafka_key"] = pa.array([m["key"] for m in meta], type=pa.string())
    names = [*order, *META_COLUMNS]
    return pa.table([arrays[n] for n in names], names=names), quarantined, notes


def _message_dict(msg, record: dict | None) -> dict:
    ts_type, ts = msg.timestamp()
    key = msg.key()
    return {
        "partition": msg.partition(), "offset": msg.offset(),
        "timestamp": datetime.fromtimestamp(ts / 1000, tz=UTC).replace(tzinfo=None) if ts_type and ts > 0 else None,
        "key": key.decode("utf-8", "replace") if isinstance(key, bytes) else key,
        "record": record,
    }


class KafkaConnector(Connector):
    type = "kafka"
    label = "Apache Kafka"
    category = "streaming"
    description = "Consume JSON topics in micro-batches into Bronze, committing offsets after each write (at-least-once)."
    modes = ["streaming"]
    capabilities = ["topic discovery", "schema inference from sampled messages", "micro-batch consumption",
                    "offsets committed after the Bronze write", "schema enforcement with quarantine", "SASL / SSL"]
    fields = [
        ConfigField("bootstrap_servers", "Bootstrap servers", required=False, placeholder="kafka:9092",
                    help="Comma-separated host:port list. Leave empty to use the platform broker."),
        ConfigField("topics", "Topics", type="textarea", required=False, placeholder="orbit.demo.order_events",
                    help="One topic per line. Leave empty to discover every non-internal topic."),
        ConfigField("value_format", "Message format", type="select", options=["json", "text"], default="json", required=False,
                    help="json: each message is one JSON object (nested objects are flattened). text: one 'value' column."),
        ConfigField("start_from", "Start position for a new job", type="select", options=["earliest", "latest"], default="earliest", required=False,
                    help="Where a job's first batch starts when its consumer group has no committed offsets yet."),
        ConfigField("max_batch_messages", "Max messages per batch", type="number", default=5000, required=False),
        ConfigField("security_protocol", "Security protocol", type="select",
                    options=["PLAINTEXT", "SASL_PLAINTEXT", "SASL_SSL", "SSL"], default="PLAINTEXT", required=False),
        ConfigField("sasl_mechanism", "SASL mechanism", type="select", options=["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"],
                    default="PLAIN", required=False, show_if={"field": "security_protocol", "values": ["SASL_PLAINTEXT", "SASL_SSL"]}),
        ConfigField("username", "Username", show_if={"field": "security_protocol", "values": ["SASL_PLAINTEXT", "SASL_SSL"]}),
        ConfigField("password", "Password", type="password", secret=True,
                    show_if={"field": "security_protocol", "values": ["SASL_PLAINTEXT", "SASL_SSL"]}),
    ]

    # ── configuration ────────────────────────────────────────────────────
    def bootstrap(self) -> str:
        return str(self.value("bootstrap_servers") or get_settings().kafka_bootstrap).strip()

    def topics(self) -> list[str]:
        return [t.strip() for t in str(self.config.get("topics") or "").splitlines() if t.strip()]

    def _int(self, name: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(float(self.value(name, default)))))
        except (TypeError, ValueError):
            return default

    def validate(self) -> list[dict]:
        errors = super().validate()
        for part in self.bootstrap().split(","):
            host, _, port = part.strip().rpartition(":")
            if not host or not port.isdigit():
                errors.append({"field": "bootstrap_servers", "message": f"'{part.strip()}' is not host:port"})
                break
        for t in self.topics():
            if not TOPIC_NAME.match(t):
                errors.append({"field": "topics", "message": f"'{t}' is not a valid topic name"})
                break
        mx = self.config.get("max_batch_messages")
        try:
            out_of_range = mx not in (None, "") and not 1 <= float(mx) <= 50000
        except (TypeError, ValueError):
            out_of_range = False  # reported by the base number check
        if out_of_range:
            errors.append({"field": "max_batch_messages", "message": "Max messages per batch must be between 1 and 50,000"})
        return errors

    def client_conf(self) -> dict:
        proto = str(self.value("security_protocol", "PLAINTEXT"))
        conf: dict[str, Any] = {"bootstrap.servers": self.bootstrap(), "security.protocol": proto,
                                "socket.timeout.ms": 10000, "socket.connection.setup.timeout.ms": 10000}
        if proto.startswith("SASL"):
            conf.update({"sasl.mechanism": self.value("sasl_mechanism", "PLAIN"),
                         "sasl.username": self.config.get("username") or "", "sasl.password": self.secrets.get("password") or ""})
        return conf

    def admin(self):
        return _kafka().admin.AdminClient(self.client_conf())

    def consumer(self, group_id: str, **extra):
        conf = {**self.client_conf(), "group.id": group_id, "enable.auto.commit": False,
                "enable.auto.offset.store": False, "auto.offset.reset": self.value("start_from", "earliest"), **extra}
        return _kafka().Consumer(conf)

    def _metadata(self, timeout: float = 8):
        try:
            return self.admin().list_topics(timeout=timeout)
        except _kafka().KafkaException as exc:
            raise ConnectorError(f"Cannot reach Kafka at {self.bootstrap()}: {exc.args[0] if exc.args else exc}") from exc

    def _topic_partitions(self, md, topic: str) -> list[int]:
        t = md.topics.get(topic)
        if t is None or (t.error is not None and t.error.code() != 0):
            raise DataError(f"Topic '{topic}' does not exist on {self.bootstrap()}")
        return sorted(t.partitions)

    def watermarks(self, topic: str, partitions: list[int], consumer=None) -> dict[int, tuple[int, int]]:
        """partition → (low, high) offsets. `high - low` = messages currently retained."""
        TP = _kafka().TopicPartition
        own = consumer is None
        c = consumer or self.consumer("orbit-offset-probe")
        try:
            return {p: c.get_watermark_offsets(TP(topic, p), timeout=10, cached=False) for p in partitions}
        finally:
            if own:
                c.close()

    def group_offsets(self, topic: str, group_id: str) -> dict:
        """Committed position and lag of a consumer group on a topic (no group join, read-only)."""
        md = self._metadata()
        parts = self._topic_partitions(md, topic)
        TP = _kafka().TopicPartition
        c = self.consumer(group_id)
        try:
            committed = committed_offsets(c, [TP(topic, p) for p in parts])
            marks = self.watermarks(topic, parts, c)
        finally:
            c.close()
        start_latest = self.value("start_from", "earliest") == "latest"
        rows, lag = [], 0
        for p in parts:
            low, high = marks[p]
            pos = committed.get(p, -1)
            # no committed offset yet: lag = what the first batch would read
            effective = pos if pos >= 0 else (high if start_latest else low)
            behind = max(0, high - max(effective, low))
            lag += behind
            rows.append({"partition": p, "committed": pos if pos >= 0 else None, "low": low, "high": high, "lag": behind})
        return {"topic": topic, "group_id": group_id, "lag": lag, "end_offset": sum(r["high"] for r in rows), "partitions": rows,
                "committed_total": sum(r["committed"] or 0 for r in rows), "has_commits": any(r["committed"] is not None for r in rows)}

    def peek(self, topic: str, n: int = 20, timeout_s: float = 8) -> list:
        """The latest `n` messages per partition (raw confluent Message objects), without committing anything."""
        md = self._metadata()
        parts = self._topic_partitions(md, topic)
        TP = _kafka().TopicPartition
        c = self.consumer("orbit-peek")
        try:
            marks = self.watermarks(topic, parts, c)
            assign = {p: max(lo, hi - n) for p, (lo, hi) in marks.items() if hi > lo}
            if not assign:
                return []
            c.assign([TP(topic, p, off) for p, off in assign.items()])
            remaining = {p for p in assign}
            out, deadline = [], time.monotonic() + timeout_s
            while remaining and time.monotonic() < deadline:
                for m in c.consume(num_messages=500, timeout=0.5):
                    if m.error():
                        continue
                    out.append(m)
                    if m.offset() + 1 >= marks[m.partition()][1]:
                        remaining.discard(m.partition())
            return out
        finally:
            c.close()

    # ── Connector interface ──────────────────────────────────────────────
    def test(self) -> str:
        md = self._metadata()
        visible = [t for t in md.topics if not t.startswith("__")]
        missing = [t for t in self.topics() if t not in md.topics]
        if missing:
            raise ConnectorError(f"Connected, but topic(s) not found: {', '.join(missing)}. Create them first "
                                 f"(Kafka Streaming page) — this broker does not auto-create topics.", retryable=False)
        scope = f"{len(self.topics())} configured topic(s) found" if self.topics() else f"{len(visible)} topic(s) visible"
        return f"Connected to {len(md.brokers)} broker(s) at {self.bootstrap()} · cluster {md.cluster_id} · {scope}"

    def _names(self, md) -> list[str]:
        return self.topics() or sorted(t for t in md.topics if not t.startswith("__"))

    def discover(self, sample_size: int = 50) -> list[DiscoveredObject]:
        md = self._metadata()
        fmt = str(self.value("value_format", "json"))
        out = []
        for topic in self._names(md):
            if topic not in md.topics:
                out.append(DiscoveredObject(name=topic, object_type="topic", schema=[], warnings=["Topic does not exist on the broker."]))
                continue
            parts = sorted(md.topics[topic].partitions)
            marks = self.watermarks(topic, parts)
            retained = sum(hi - lo for lo, hi in marks.values())
            msgs = self.peek(topic, n=max(1, DISCOVERY_SAMPLE // max(1, len(parts))))
            decoded, bad = [], 0
            for m in msgs:
                rec, _ = decode_value(m.value(), fmt)
                if rec is None:
                    bad += 1
                else:
                    decoded.append(_message_dict(m, rec))
            if not decoded:
                warn = ("The topic has no messages yet, so no schema could be inferred. Produce some messages "
                        "(e.g. start the demo producer) and refresh discovery." if not msgs
                        else f"None of the {len(msgs)} sampled message(s) could be decoded as {fmt}.")
                out.append(DiscoveredObject(name=topic, object_type="topic", schema=[], warnings=[warn], row_estimate=retained))
                continue
            table, mismatched, _ = build_table(decoded, infer_record_schema([d["record"] for d in decoded]))
            warnings = [f"Schema inferred from the latest {len(msgs)} message(s) across {len(parts)} partition(s); "
                        "new fields that appear later are added on ingestion, values of the wrong type are quarantined."]
            if bad:
                warnings.append(f"{bad} of {len(msgs)} sampled message(s) are not valid {fmt} objects — they will be quarantined.")
            if mismatched:
                warnings.append(f"{len(mismatched)} sampled message(s) have values that do not fit the inferred types "
                                f"(e.g. {mismatched[0]['reason']}) — they will be quarantined.")
            meta = infer(table, sample_size, warnings)
            meta["row_estimate"] = retained  # exact: messages currently retained by the broker
            meta["primary_key"] = []  # keys are not unique in an event stream; (kafka_partition, kafka_offset) is
            out.append(DiscoveredObject(name=topic, object_type="topic", **meta))
        if not out:
            raise DataError("No topics found. Create a topic first (Kafka Streaming page) or list topic names in the source settings.")
        return out

    def read(self, object_name: str, *, watermark_column: str | None = None, watermark_value: str | None = None,
             limit: int | None = None) -> ReadResult:
        group = self.config.get("group_id")
        if not group:
            raise DataError("Kafka reads need a consumer group; they run through a streaming ingestion job")
        topic = object_name
        max_n = limit or self._int("max_batch_messages", 5000, 1, 50000)
        fmt = str(self.value("value_format", "json"))
        k = _kafka()
        md = self._metadata()
        parts = self._topic_partitions(md, topic)
        c = self.consumer(group)
        notes: list[str] = []
        try:
            committed = committed_offsets(c, [k.TopicPartition(topic, p) for p in parts])
            marks = self.watermarks(topic, parts, c)
            latest = self.value("start_from", "earliest") == "latest"
            start: dict[int, int] = {}
            for p in parts:
                low, high = marks[p]
                pos = committed.get(p, -1)
                s = pos if pos >= 0 else (high if latest else low)
                if s < low:
                    notes.append(f"Partition {p}: {low - s:,} message(s) expired (retention) before they were ingested")
                    s = low
                start[p] = s
            end = {p: marks[p][1] for p in parts}
            nxt = dict(start)
            pending = [p for p in parts if start[p] < end[p]]
            messages: list[dict] = []
            quarantined: list[dict] = []
            if pending:
                c.assign([k.TopicPartition(topic, p, start[p]) for p in pending])
                open_parts = set(pending)
                deadline = time.monotonic() + 60
                while open_parts and len(messages) + len(quarantined) < max_n and time.monotonic() < deadline:
                    batch = c.consume(num_messages=min(1000, max_n - len(messages) - len(quarantined)), timeout=1.0)
                    for m in batch:
                        if m.error():
                            if m.error().code() == k.KafkaError._PARTITION_EOF:
                                continue
                            raise ConnectorError(f"Kafka error on {topic}[{m.partition()}]: {m.error().str()}")
                        p, off = m.partition(), m.offset()
                        if p not in open_parts or off >= end[p]:
                            continue
                        rec, reason = decode_value(m.value(), fmt)
                        if rec is None:
                            raw = m.value()
                            text = raw.decode("utf-8", "replace")[:MAX_VALUE_PREVIEW] if isinstance(raw, bytes) else None
                            quarantined.append({"row": {"partition": p, "offset": off, "key": _message_dict(m, None)["key"], "value": text},
                                                "reason": reason})
                        else:
                            messages.append(_message_dict(m, rec))
                        nxt[p] = off + 1
                        if nxt[p] >= end[p]:
                            open_parts.discard(p)
                if open_parts and time.monotonic() >= deadline:
                    notes.append("Batch time limit reached; remaining messages are read by the next batch")
        finally:
            c.close()

        table, schema_bad, build_notes = build_table(messages, self.config.get("schema"))
        quarantined += schema_bad
        notes += build_notes
        read_n = sum(nxt[p] - start[p] for p in parts)
        left = sum(max(0, end[p] - nxt[p]) for p in parts)
        span = ", ".join(f"p{p}:{start[p]}→{nxt[p]}" for p in parts if nxt[p] != start[p])
        notes.insert(0, f"Consumed {read_n:,} message(s) from {topic} as group {group}" + (f" ({span})" if span else "")
                     + (f"; {left:,} more waiting (batch limit {max_n:,})" if left else ""))
        if schema_bad:
            notes.append(f"{len(schema_bad)} message(s) do not match the discovered schema and will be quarantined")

        to_commit = {p: nxt[p] for p in parts if nxt[p] != committed.get(p, -1)}

        def ack() -> None:
            if not to_commit:
                return
            cc = self.consumer(group)
            try:
                cc.commit(offsets=[k.TopicPartition(topic, p, off) for p, off in to_commit.items()], asynchronous=False)
            finally:
                cc.close()

        return ReadResult(
            table=table, quarantined=quarantined, notes=notes, ack=ack,
            watermark_max=" ".join(f"{p}:{o}" for p, o in sorted(nxt.items()))[:64],
            meta={"offsets_from": " ".join(f"{p}:{o}" for p, o in sorted(start.items()))[:64],
                  "messages_read": read_n, "remaining": left},
        )
