"""Connector catalogue, data sources (test, discovery, activation) and their discovered objects."""
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require
from app.db.session import get_db
from app.models import DataSource, SourceObject, User
from app.schemas.sources import SourceCreate, SourceObjectOut, SourceUpdate
from app.services import sources as svc

router = APIRouter(tags=["sources"])


@router.get("/connectors", summary="Available connectors and their configuration fields")
def connectors(_: User = Depends(get_current_user)):
    return svc.catalogue()


@router.get("/sources")
def list_sources(status: str | None = None, connector_type: str | None = None, q: str | None = None,
                 db: Session = Depends(get_db), _: User = Depends(require("sources.read"))):
    stmt = select(DataSource)
    if status:
        stmt = stmt.where(DataSource.status == status)
    if connector_type:
        stmt = stmt.where(DataSource.connector_type == connector_type)
    if q:
        stmt = stmt.where(func.lower(DataSource.name).contains(q.lower()))
    return [svc.source_out(db, s) for s in db.scalars(stmt.order_by(DataSource.created_at.desc()))]


@router.post("/sources", status_code=201, summary="Register a source (credentials are encrypted, the source starts as draft)")
def create_source(body: SourceCreate, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    s = svc.create_source(db, user, name=body.name.strip(), connector_type=body.connector_type, config=body.config,
                          description=body.description)
    db.commit()
    return svc.source_out(db, s)


@router.get("/sources/{source_id}")
def get_source(source_id: str, db: Session = Depends(get_db), _: User = Depends(require("sources.read"))):
    return svc.source_out(db, svc.get_source(db, source_id))


@router.patch("/sources/{source_id}", summary="Change name, description or configuration (a masked secret keeps its value)")
def update_source(source_id: str, body: SourceUpdate, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    s = svc.update_source(db, user, svc.get_source(db, source_id), name=body.name, config=body.config, description=body.description)
    db.commit()
    return svc.source_out(db, s)


@router.post("/sources/{source_id}/test", summary="Test the connection")
def test_source(source_id: str, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    res = svc.test_source(db, user, svc.get_source(db, source_id))
    db.commit()
    return res


@router.post("/sources/{source_id}/discover", response_model=list[SourceObjectOut],
             summary="Discover tables / endpoints / topics with their schema, sample rows and watermark candidates")
def discover(source_id: str, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    objs = svc.discover_source(db, user, svc.get_source(db, source_id))
    out = [SourceObjectOut.model_validate(o) for o in objs]
    db.commit()
    return out


@router.post("/sources/{source_id}/write-access", summary="Allow or forbid pipelines to write into this database (Database output)")
def write_access(source_id: str, body: dict, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    from app.core.errors import ValidationFailed
    from app.services.audit import audit

    s = svc.get_source(db, source_id)
    if s.connector_type not in ("postgres", "mysql"):
        raise ValidationFailed("Only PostgreSQL and MySQL sources can receive pipeline outputs")
    s.write_enabled = bool(body.get("enabled"))
    audit(db, actor=user, action="source.write_access", resource_type="source", resource_id=s.id, details={"enabled": s.write_enabled})
    db.commit()
    return svc.source_out(db, s)


@router.post("/sources/{source_id}/activate")
def activate(source_id: str, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    s = svc.activate_source(db, user, svc.get_source(db, source_id))
    db.commit()
    return svc.source_out(db, s)


@router.post("/sources/{source_id}/disable")
def disable(source_id: str, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    s = svc.disable_source(db, user, svc.get_source(db, source_id))
    db.commit()
    return svc.source_out(db, s)


@router.delete("/sources/{source_id}", status_code=204)
def delete(source_id: str, db: Session = Depends(get_db), user: User = Depends(require("sources.write"))):
    svc.delete_source(db, user, svc.get_source(db, source_id))
    db.commit()


@router.get("/sources/{source_id}/objects", response_model=list[SourceObjectOut])
def objects(source_id: str, db: Session = Depends(get_db), _: User = Depends(require("sources.read"))):
    s = svc.get_source(db, source_id)
    return db.scalars(select(SourceObject).where(SourceObject.source_id == s.id).order_by(SourceObject.name)).all()
