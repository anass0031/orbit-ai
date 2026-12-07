"""Data domains: business groups of Bronze, Silver and Gold datasets, and the catalogue organised by domain."""
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require
from app.core.permissions import can_read_dataset
from app.db.session import get_db
from app.models import Dataset, DatasetVersion, DataSource, User
from app.services import domains as svc
from app.services.audit import audit

router = APIRouter(prefix="/domains", tags=["domains"])


class DomainIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    color: str | None = Field(default=None, max_length=16)


class DomainPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1000)
    color: str | None = Field(default=None, max_length=16)


class AssignIn(BaseModel):
    dataset_ids: list[str] = Field(min_length=1, max_length=500)
    domain_id: str | None = None  # null = remove from its domain
    follow_lineage: bool = False  # also move what they were built from / produce, when it has no domain yet


class OrganizeIn(BaseModel):
    apply: bool = False


class SourceDomainIn(BaseModel):
    domain_id: str | None = None
    apply_to_datasets: bool = True  # give the domain to the Bronze datasets of this source that have none


@router.get("", summary="Domains with their datasets per layer, freshness and quality (what the user may read)")
def list_domains(db: Session = Depends(get_db), user: User = Depends(require("datasets.read"))):
    return svc.listing(db, user)


@router.get("/catalog", summary="The catalogue organised by domain: every readable dataset with its domain and what it was built from")
def catalog(db: Session = Depends(get_db), user: User = Depends(require("datasets.read"))):
    readable = {d.id: d for d in db.scalars(select(Dataset)) if can_read_dataset(user.role, d)}
    current = {dv.dataset_id: dv for dv in db.scalars(select(DatasetVersion).join(Dataset, Dataset.current_version_id == DatasetVersion.id))}
    items = []
    for d in sorted(readable.values(), key=svc.sort_key):
        dv = current.get(d.id)
        built_from = sorted({x["qualified_name"] for x in (dv.lineage if dv else None) or [] if x.get("dataset_id") in readable})
        items.append({"id": d.id, "qualified_name": d.qualified_name, "layer": d.layer, "name": d.name, "description": d.description,
                      "domain_id": d.domain_id, "model_role": d.model_role, "row_count": d.row_count, "size_bytes": d.size_bytes,
                      "quality_score": d.quality_score, "last_updated_at": d.last_updated_at, "current_version": d.current_version,
                      "tags": d.tags or [], "columns": len([c for c in d.schema or [] if not c.get("metadata")]), "built_from": built_from})
    return {"domains": svc.listing(db, user), "datasets": items}


@router.post("", status_code=201)
def create_domain(body: DomainIn, db: Session = Depends(get_db), user: User = Depends(require("domains.manage"))):
    d = svc.create(db, user, body.name, body.description, body.color)
    db.commit()
    return svc.domain_out(d)


@router.patch("/{domain_id}")
def update_domain(domain_id: str, body: DomainPatch, db: Session = Depends(get_db), user: User = Depends(require("domains.manage"))):
    d = svc.update_domain(db, user, svc.get(db, domain_id), body.model_dump(exclude_unset=True))
    db.commit()
    return svc.domain_out(d)


@router.delete("/{domain_id}", status_code=204, summary="Delete a domain; its datasets are kept, without a domain")
def delete_domain(domain_id: str, db: Session = Depends(get_db), user: User = Depends(require("domains.manage"))):
    svc.delete(db, user, svc.get(db, domain_id))
    db.commit()
    return Response(status_code=204)


@router.post("/assign", summary="Move datasets into a domain (or out of any domain)")
def assign(body: AssignIn, db: Session = Depends(get_db), user: User = Depends(require("domains.manage"))):
    moved = svc.assign(db, user, body.dataset_ids, body.domain_id, follow_lineage=body.follow_lineage)
    db.commit()
    return {"moved": [d.qualified_name for d in moved]}


@router.post("/organize", summary="Group the datasets without a domain from their lineage (apply=false only shows the plan)")
def organize(body: OrganizeIn, db: Session = Depends(get_db), user: User = Depends(require("domains.manage"))):
    plan = svc.organize(db, user, apply=body.apply)
    if body.apply:
        db.commit()
    return {**plan, "applied": body.apply}


@router.put("/sources/{source_id}", summary="Domain of a source: given to the Bronze datasets it loads")
def source_domain(source_id: str, body: SourceDomainIn, db: Session = Depends(get_db), user: User = Depends(require("domains.manage"))):
    from app.services.sources import get_source

    s: DataSource = get_source(db, source_id)
    if body.domain_id:
        svc.get(db, body.domain_id)
    s.domain_id = body.domain_id
    given = []
    if body.domain_id and body.apply_to_datasets:
        for d in db.scalars(select(Dataset).where(Dataset.layer == "bronze", Dataset.domain_id.is_(None))):
            dv = db.get(DatasetVersion, d.current_version_id) if d.current_version_id else None
            src = svc.source_of(db, dv)
            if src is not None and src.id == s.id:
                d.domain_id = body.domain_id
                given.append(d.qualified_name)
    audit(db, actor=user, action="source.domain", resource_type="source", resource_id=s.id, details={"domain_id": body.domain_id, "datasets": given})
    db.commit()
    return {"source_id": s.id, "domain_id": s.domain_id, "datasets": given}
