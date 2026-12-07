"""Analyst workspace API: dashboards, glossary, scheduled reports & data alerts, favourites."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require
from app.core.errors import NotFound, ValidationFailed
from app.db.session import get_db
from app.models import Favorite, GlossaryTerm, User
from app.services import catalog_docs, dashboards, subscriptions

router = APIRouter(tags=["analyst workspace"])


# ── dashboards ──
class DataBody(BaseModel):
    values: dict = Field(default_factory=dict)


@router.get("/dashboards")
def list_dashboards(db: Session = Depends(get_db), user: User = Depends(require("dashboards.read"))):
    return dashboards.listing(db, user)


@router.post("/dashboards", status_code=201)
def create_dashboard(body: dict, db: Session = Depends(get_db), user: User = Depends(require("dashboards.write"))):
    d = dashboards.create(db, user, body)
    db.commit()
    return dashboards.out(d)


@router.get("/dashboards/{dashboard_id}")
def get_dashboard(dashboard_id: str, db: Session = Depends(get_db), user: User = Depends(require("dashboards.read"))):
    return dashboards.out(dashboards.get(db, user, dashboard_id))


@router.put("/dashboards/{dashboard_id}")
def update_dashboard(dashboard_id: str, body: dict, db: Session = Depends(get_db), user: User = Depends(require("dashboards.write"))):
    d = dashboards.update(db, user, dashboards.get(db, user, dashboard_id), body)
    db.commit()
    return dashboards.out(d)


@router.post("/dashboards/{dashboard_id}/widgets", summary="Add a widget (used by SQL Studio and the AI analyst)")
def add_widget(dashboard_id: str, body: dict, db: Session = Depends(get_db), user: User = Depends(require("dashboards.write"))):
    d = dashboards.add_widget(db, user, dashboards.get(db, user, dashboard_id), body)
    db.commit()
    return dashboards.out(d)


@router.post("/dashboards/{dashboard_id}/duplicate", status_code=201)
def duplicate_dashboard(dashboard_id: str, db: Session = Depends(get_db), user: User = Depends(require("dashboards.write"))):
    d = dashboards.duplicate(db, user, dashboards.get(db, user, dashboard_id))
    db.commit()
    return dashboards.out(d)


@router.delete("/dashboards/{dashboard_id}", status_code=204)
def delete_dashboard(dashboard_id: str, db: Session = Depends(get_db), user: User = Depends(require("dashboards.write"))):
    dashboards.delete(db, user, dashboards.get(db, user, dashboard_id))
    db.commit()


@router.post("/dashboards/{dashboard_id}/data", summary="Compute every widget with the viewer's rights and the filter values")
def dashboard_data(dashboard_id: str, body: DataBody, widget_id: str | None = None, db: Session = Depends(get_db),
                   user: User = Depends(require("dashboards.read"))):
    return dashboards.data(db, user, dashboards.get(db, user, dashboard_id), body.values, widget_id)


# ── glossary ──
class TermBody(BaseModel):
    name: str = Field(max_length=120)
    definition: str = Field(max_length=4000)
    synonyms: list[str] = Field(default_factory=list)
    links: list[dict] = Field(default_factory=list)


@router.get("/glossary")
def glossary(q: str | None = None, db: Session = Depends(get_db), _: User = Depends(require("glossary.read"))):
    return catalog_docs.terms(db, q)


@router.post("/glossary", status_code=201)
def create_term(body: TermBody, db: Session = Depends(get_db), user: User = Depends(require("catalog.document"))):
    t = catalog_docs.create_term(db, user, name=body.name, definition=body.definition, synonyms=body.synonyms, links=body.links)
    db.commit()
    return catalog_docs.term_out(t)


def _term(db: Session, term_id: str) -> GlossaryTerm:
    t = db.get(GlossaryTerm, term_id)
    if t is None:
        raise NotFound("Term not found")
    return t


@router.put("/glossary/{term_id}")
def update_term(term_id: str, body: TermBody, db: Session = Depends(get_db), user: User = Depends(require("catalog.document"))):
    t = catalog_docs.update_term(db, user, _term(db, term_id), name=body.name, definition=body.definition, synonyms=body.synonyms,
                                 links=body.links)
    db.commit()
    return catalog_docs.term_out(t)


@router.delete("/glossary/{term_id}", status_code=204)
def delete_term(term_id: str, db: Session = Depends(get_db), user: User = Depends(require("catalog.document"))):
    from app.services.audit import audit

    t = _term(db, term_id)
    audit(db, actor=user, action="glossary.delete", resource_type="glossary_term", resource_id=t.id, details={"name": t.name})
    db.delete(t)
    db.commit()


# ── scheduled reports & data alerts ──
@router.get("/reports")
def list_reports(db: Session = Depends(get_db), user: User = Depends(require("reports.write"))):
    return subscriptions.listing(db, user)


@router.post("/reports", status_code=201)
def create_report(body: dict, db: Session = Depends(get_db), user: User = Depends(require("reports.write"))):
    s = subscriptions.create(db, user, body)
    db.commit()
    return subscriptions.out(db, s)


@router.put("/reports/{sub_id}")
def update_report(sub_id: str, body: dict, db: Session = Depends(get_db), user: User = Depends(require("reports.write"))):
    s = subscriptions.update(db, user, subscriptions.get(db, user, sub_id), body)
    db.commit()
    return subscriptions.out(db, s)


@router.post("/reports/{sub_id}/run", summary="Run the report / check the alert now")
def run_report(sub_id: str, db: Session = Depends(get_db), user: User = Depends(require("reports.write"))):
    s = subscriptions.get(db, user, sub_id)
    entry = subscriptions.run_now(db, user, s)
    db.commit()
    return {"result": entry, "report": subscriptions.out(db, s)}


@router.delete("/reports/{sub_id}", status_code=204)
def delete_report(sub_id: str, db: Session = Depends(get_db), user: User = Depends(require("reports.write"))):
    subscriptions.delete(db, user, subscriptions.get(db, user, sub_id))
    db.commit()


# ── favourites ──
class FavBody(BaseModel):
    kind: str
    ref_id: str = Field(max_length=32)


@router.get("/favorites")
def favorites(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [{"kind": f.kind, "ref_id": f.ref_id, "created_at": f.created_at}
            for f in db.scalars(select(Favorite).where(Favorite.user_id == user.id).order_by(Favorite.created_at.desc()))]


@router.post("/favorites", status_code=201)
def add_favorite(body: FavBody, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if body.kind not in ("query", "dashboard", "dataset"):
        raise ValidationFailed("Kind must be query, dashboard or dataset", details=[{"field": "kind", "message": "unknown"}])
    if not db.scalar(select(Favorite).where(Favorite.user_id == user.id, Favorite.kind == body.kind, Favorite.ref_id == body.ref_id)):
        db.add(Favorite(user_id=user.id, kind=body.kind, ref_id=body.ref_id))
        db.commit()
    return {"kind": body.kind, "ref_id": body.ref_id}


@router.delete("/favorites/{kind}/{ref_id}", status_code=204)
def remove_favorite(kind: str, ref_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.execute(sa_delete(Favorite).where(Favorite.user_id == user.id, Favorite.kind == kind, Favorite.ref_id == ref_id))
    db.commit()
