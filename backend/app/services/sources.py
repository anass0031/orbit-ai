"""Data sources: registration, encrypted credentials, connection test, schema discovery, activation.

Lifecycle: draft → (successful test) → active → disabled. A source whose test later fails becomes `error`.
Ingestion jobs can only be created on an active source. Changing the configuration sends the source back to
draft: it must be tested again.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.connectors.base import Connector, ConnectorError
from app.connectors.kafka import KafkaConnector
from app.connectors.rest import RestApiConnector
from app.connectors.sql import MySQLConnector, PostgresConnector
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.security import MASK, decrypt_secret, encrypt_secret
from app.db.base import utcnow
from app.ingestion.schema import diff_schema
from app.models import DataSource, IngestionJob, IngestionRun, SourceObject, User
from app.services.audit import audit

CONNECTORS: dict[str, type[Connector]] = {
    c.type: c for c in (PostgresConnector, MySQLConnector, RestApiConnector, KafkaConnector)
}
TEST_TIMEOUT_S = 20
DISCOVER_TIMEOUT_S = 120
_pool = ThreadPoolExecutor(max_workers=4)


def connector_class(connector_type: str) -> type[Connector]:
    cls = CONNECTORS.get(connector_type)
    if cls is None:
        raise ValidationFailed(f"Unknown connector '{connector_type}'. Available: {', '.join(CONNECTORS)}",
                               details=[{"field": "connector_type", "message": "unknown connector"}])
    return cls


def catalogue() -> list[dict]:
    return [c.describe() for c in CONNECTORS.values()]


# ── secrets ───────────────────────────────────────────────────────────────
def load_secrets(s: DataSource) -> dict:
    return json.loads(decrypt_secret(s.secret_ciphertext)) if s.secret_ciphertext else {}


def connector_for(s: DataSource) -> Connector:
    return connector_class(s.connector_type)(s.config or {}, load_secrets(s))


def split_config(connector_type: str, config: dict) -> tuple[dict, dict]:
    """Separate secret fields (password, token…) from the plain configuration stored in clear."""
    secret_names = {f.name for f in connector_class(connector_type).fields if f.secret}
    plain = {k: v for k, v in config.items() if k not in secret_names}
    secret = {k: v for k, v in config.items() if k in secret_names and v not in (None, "", MASK)}
    return plain, secret


def source_out(db: Session, s: DataSource) -> dict:
    cfg = dict(s.config or {})
    for f in connector_class(s.connector_type).fields:
        if f.secret:
            cfg[f.name] = MASK if f.name in load_secrets(s) else ""
    last_run = db.scalar(select(IngestionRun).join(IngestionJob, IngestionJob.id == IngestionRun.job_id)
                         .where(IngestionJob.source_id == s.id).order_by(IngestionRun.queued_at.desc()).limit(1))
    n_objects = db.scalar(select(func.count()).select_from(SourceObject).where(SourceObject.source_id == s.id)) or 0
    n_jobs = db.scalar(select(func.count()).select_from(IngestionJob).where(IngestionJob.source_id == s.id)) or 0
    return {
        "id": s.id, "name": s.name, "connector_type": s.connector_type, "category": s.category, "status": s.status,
        "description": s.description, "config": cfg, "has_secret": bool(s.secret_ciphertext), "owner_id": s.owner_id,
        "last_tested_at": s.last_tested_at, "last_test_ok": s.last_test_ok, "last_test_message": s.last_test_message,
        "last_sync_at": s.last_sync_at, "created_at": s.created_at, "updated_at": s.updated_at,
        "objects": n_objects, "jobs": n_jobs, "write_enabled": bool(s.write_enabled), "domain_id": s.domain_id,
        "last_run": {"id": last_run.id, "status": last_run.status, "records_out": last_run.records_out,
                     "finished_at": last_run.finished_at, "error_message": last_run.error_message} if last_run else None,
    }


def get_source(db: Session, source_id: str) -> DataSource:
    s = db.get(DataSource, source_id)
    if s is None:
        raise NotFound("Source not found")
    return s


def _unique_name(db: Session, name: str, exclude_id: str | None = None) -> None:
    existing = db.scalar(select(DataSource).where(func.lower(DataSource.name) == name.lower()))
    if existing and existing.id != exclude_id:
        raise Conflict(f"A source named '{name}' already exists", details=[{"field": "name", "message": "name already used"}])


# ── create / update ───────────────────────────────────────────────────────
def create_source(db: Session, user: User, *, name: str, connector_type: str, config: dict,
                  description: str | None) -> DataSource:
    cls = connector_class(connector_type)
    _unique_name(db, name)
    plain, secret = split_config(connector_type, config)
    errors = cls(plain, secret).validate()
    if errors:
        raise ValidationFailed("Connector configuration is invalid", details=errors)
    s = DataSource(name=name, connector_type=connector_type, category=cls.category, status="draft",
                   description=description, config=plain, owner_id=user.id,
                   secret_ciphertext=encrypt_secret(json.dumps(secret)) if secret else None)
    db.add(s)
    db.flush()
    audit(db, actor=user, action="source.create", resource_type="source", resource_id=s.id,
          details={"name": name, "connector_type": connector_type})
    return s


def update_source(db: Session, user: User, s: DataSource, *, name: str | None, config: dict | None,
                  description: str | None) -> DataSource:
    changes: dict = {}
    if name and name != s.name:
        _unique_name(db, name, exclude_id=s.id)
        changes["name"] = [s.name, name]
        s.name = name
    if description is not None:
        s.description = description
    if config is not None:
        plain, secret = split_config(s.connector_type, config)
        merged = {**load_secrets(s), **secret}  # a masked / empty secret keeps the stored value
        errors = connector_class(s.connector_type)(plain, merged).validate()
        if errors:
            raise ValidationFailed("Connector configuration is invalid", details=errors)
        changes["config_keys"] = sorted(set(plain) | set(secret))
        s.config = plain
        s.secret_ciphertext = encrypt_secret(json.dumps(merged)) if merged else None
        s.last_test_ok = None  # the new configuration must be tested before the source is active again
        if s.status in ("active", "error"):
            s.status = "draft"
    audit(db, actor=user, action="source.update", resource_type="source", resource_id=s.id, details=changes)
    return s


# ── test / discover / activate ────────────────────────────────────────────
def test_source(db: Session, user: User, s: DataSource) -> dict:
    conn = connector_for(s)
    errors = conn.validate()
    if errors:
        raise ValidationFailed("Connector configuration is invalid", details=errors)
    started = utcnow()
    try:
        msg = _pool.submit(conn.test).result(timeout=TEST_TIMEOUT_S)
        ok = True
    except FutTimeout:
        ok, msg = False, f"Connection test timed out after {TEST_TIMEOUT_S}s — check host, port and network reachability."
    except ConnectorError as exc:
        ok, msg = False, str(exc)
    except Exception as exc:  # noqa: BLE001 - any driver error is shown as a readable failure
        ok, msg = False, f"{type(exc).__name__}: {exc}"
    s.last_tested_at, s.last_test_ok, s.last_test_message = utcnow(), ok, msg[:2000]
    if not ok and s.status == "active":
        s.status = "error"
    elif ok and s.status == "error":
        s.status = "active"
    audit(db, actor=user, action="source.test", resource_type="source", resource_id=s.id, details={"ok": ok})
    return {"ok": ok, "message": s.last_test_message, "tested_at": s.last_tested_at,
            "duration_ms": int((utcnow() - started).total_seconds() * 1000)}


def discover_source(db: Session, user: User, s: DataSource) -> list[SourceObject]:
    try:
        found = _pool.submit(connector_for(s).discover).result(timeout=DISCOVER_TIMEOUT_S)
    except FutTimeout as exc:
        raise ValidationFailed("Schema discovery timed out") from exc
    except ConnectorError as exc:
        raise ValidationFailed(f"Discovery failed: {exc}") from exc
    now = utcnow()
    existing = {o.name: o for o in db.scalars(select(SourceObject).where(SourceObject.source_id == s.id))}
    out = []
    for d in found:
        o = existing.get(d.name)
        if o is None:
            o = SourceObject(source_id=s.id, name=d.name, object_type=d.object_type, schema=[], schema_history=[])
            db.add(o)
        changes = diff_schema(o.schema, d.schema) if o.schema else {}
        changed = any(changes.values()) if changes else False
        if not o.schema or changed:
            o.schema_history = [*(o.schema_history or []), {"at": now.isoformat(), "changes": changes}][-20:]
        o.schema = d.schema
        o.sample_rows = d.sample_rows
        o.warnings = d.warnings + ([f"Schema changed since the last discovery: {changes}"] if changed else [])
        o.row_estimate = d.row_estimate
        o.inferred_primary_key = d.primary_key
        o.inferred_timestamp_columns = d.timestamp_columns
        o.profile = d.profile
        o.discovered_at = now
        out.append(o)
    db.flush()
    audit(db, actor=user, action="source.discover", resource_type="source", resource_id=s.id, details={"objects": len(out)})
    return out


def activate_source(db: Session, user: User, s: DataSource) -> DataSource:
    if connector_for(s).validate():
        raise ValidationFailed("Cannot activate: the configuration is invalid")
    if not s.last_test_ok:
        raise ValidationFailed("Cannot activate: run a successful connection test first")
    s.status = "active"
    audit(db, actor=user, action="source.activate", resource_type="source", resource_id=s.id)
    return s


def disable_source(db: Session, user: User, s: DataSource) -> DataSource:
    s.status = "disabled"
    audit(db, actor=user, action="source.disable", resource_type="source", resource_id=s.id)
    return s


def delete_source(db: Session, user: User, s: DataSource) -> None:
    running = db.scalar(select(func.count()).select_from(IngestionRun).join(IngestionJob, IngestionJob.id == IngestionRun.job_id)
                        .where(IngestionJob.source_id == s.id, IngestionRun.status.in_(("queued", "running"))))
    if running:
        raise Conflict("This source has queued or running ingestion runs; cancel them first")
    audit(db, actor=user, action="source.delete", resource_type="source", resource_id=s.id, details={"name": s.name})
    db.delete(s)
