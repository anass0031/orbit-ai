"""Data domains: keep related Bronze, Silver and Gold datasets together.

How a dataset gets its domain, without anyone having to think about it:
1. Bronze loaded from a source takes the domain of the source.
2. Silver / Gold built by a pipeline (or Gold models) take the domain most used by the datasets they were built from.
3. `organize()` groups the datasets still without a domain: it follows the lineage and the star-schema relationships,
   extends existing domains, and proposes a new domain for each group left (named after its source or its fact table).
An engineer or administrator can always move a dataset by hand; a hand-made choice is never overwritten.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.permissions import can_read_dataset
from app.models import DOMAIN_COLORS, Dataset, DatasetVersion, DataSource, Domain, IngestionJob, IngestionRun, User
from app.services.audit import audit

LAYER_ORDER = {"bronze": 0, "silver": 1, "gold": 2}
ROLE_ORDER = {"fact": 0, "mart": 1, "dimension": 2}
PREFIXES = re.compile(r"^(raw_|stg_|src_|fact_|dim_|mart_|agg_)", re.I)


def get(db: Session, domain_id: str) -> Domain:
    d = db.get(Domain, domain_id)
    if d is None:
        raise NotFound("Domain not found")
    return d


def _check_name(db: Session, name: str, current: str | None = None) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip())
    if not name:
        raise ValidationFailed("Give the domain a name", details=[{"field": "name", "message": "required"}])
    if len(name) > 80:
        raise ValidationFailed("80 characters at most", details=[{"field": "name", "message": "too long"}])
    other = db.scalar(select(Domain).where(func.lower(Domain.name) == name.lower()))
    if other is not None and other.id != current:
        raise Conflict(f"A domain named '{name}' already exists", details=[{"field": "name", "message": "already used"}])
    return name


def _color(c: str | None, default: str = "purple") -> str:
    if c is None:
        return default
    if c not in DOMAIN_COLORS:
        raise ValidationFailed(f"Colour must be one of {', '.join(DOMAIN_COLORS)}", details=[{"field": "color", "message": "unknown"}])
    return c


def create(db: Session, user: User | None, name: str, description: str | None = None, color: str | None = None) -> Domain:
    used = {c for (c,) in db.execute(select(Domain.color))}
    d = Domain(name=_check_name(db, name), description=(description or "").strip() or None,
               color=_color(color, next((c for c in DOMAIN_COLORS if c not in used), DOMAIN_COLORS[0])),
               owner_id=user.id if user else None)
    db.add(d)
    db.flush()
    audit(db, actor=user, action="domain.create", resource_type="domain", resource_id=d.id, details={"name": d.name})
    return d


def update_domain(db: Session, user: User, d: Domain, body: dict) -> Domain:
    if "name" in body:
        d.name = _check_name(db, body["name"], d.id)
    if "description" in body:
        d.description = (body["description"] or "").strip() or None
    if "color" in body:
        d.color = _color(body["color"])
    audit(db, actor=user, action="domain.update", resource_type="domain", resource_id=d.id, details={"name": d.name, **body})
    return d


def delete(db: Session, user: User, d: Domain) -> None:
    """The datasets of a deleted domain are kept: they simply have no domain any more."""
    db.execute(update(Dataset).where(Dataset.domain_id == d.id).values(domain_id=None))
    db.execute(update(DataSource).where(DataSource.domain_id == d.id).values(domain_id=None))
    audit(db, actor=user, action="domain.delete", resource_type="domain", resource_id=d.id, details={"name": d.name})
    db.delete(d)


def assign(db: Session, user: User, dataset_ids: list[str], domain_id: str | None, *, follow_lineage: bool = False) -> list[Dataset]:
    """Move datasets into a domain (None = no domain). follow_lineage also moves what they were built from / produce,
    when those have no domain yet."""
    if domain_id is not None:
        get(db, domain_id)
    out = []
    for ds_id in dataset_ids:
        ds = db.get(Dataset, ds_id)
        if ds is None:
            raise NotFound(f"Dataset {ds_id} not found")
        ds.domain_id = domain_id
        out.append(ds)
    if follow_lineage and domain_id is not None:
        graph = _graph(db)
        todo, seen = [d.id for d in out], {d.id for d in out}
        while todo:
            for nxt in graph[todo.pop()]:
                other = db.get(Dataset, nxt)
                if nxt not in seen and other is not None and other.domain_id is None:
                    other.domain_id = domain_id
                    seen.add(nxt)
                    todo.append(nxt)
                    out.append(other)
    audit(db, actor=user, action="domain.assign", resource_type="domain", resource_id=domain_id,
          details={"datasets": [d.qualified_name for d in out]})
    return out


# ── automatic domain ────────────────────────────────────────────────────────
def source_of(db: Session, dv: DatasetVersion | None) -> DataSource | None:
    if dv is None or not dv.ingestion_run_id:
        return None
    run = db.get(IngestionRun, dv.ingestion_run_id)
    job = db.get(IngestionJob, run.job_id) if run else None
    return db.get(DataSource, job.source_id) if job else None


def inherit(db: Session, ds: Dataset, dv: DatasetVersion) -> None:
    """Give a new dataset the domain of its source (Bronze) or of the datasets it was built from (Silver / Gold)."""
    if ds.domain_id is not None:
        return
    parents = [db.get(Dataset, x.get("dataset_id")) for x in dv.lineage or []]
    votes = Counter(p.domain_id for p in parents if p is not None and p.domain_id)
    if votes:
        ds.domain_id = votes.most_common(1)[0][0]
        return
    src = source_of(db, dv)
    if src is not None and src.domain_id:
        ds.domain_id = src.domain_id


def _graph(db: Session) -> dict[str, set[str]]:
    """Undirected links between datasets: lineage of the current version, and Gold fact → dimension relationships."""
    graph: dict[str, set[str]] = defaultdict(set)
    datasets = list(db.scalars(select(Dataset)))
    gold = {d.name: d.id for d in datasets if d.layer == "gold"}
    current = {dv.dataset_id: dv for dv in db.scalars(select(DatasetVersion).join(Dataset, Dataset.current_version_id == DatasetVersion.id))}
    for d in datasets:
        dv = current.get(d.id)
        for x in (dv.lineage if dv else None) or []:
            if x.get("dataset_id") and x["dataset_id"] != d.id:
                graph[d.id].add(x["dataset_id"])
                graph[x["dataset_id"]].add(d.id)
        for r in d.relationships or []:
            if d.layer == "gold" and r.get("dimension") in gold:
                graph[d.id].add(gold[r["dimension"]])
                graph[gold[r["dimension"]]].add(d.id)
    return graph


def _humanize(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("_", " ")).strip().title()


def organize(db: Session, user: User | None, *, apply: bool) -> dict:
    """Plan (and, with apply, carry out) the grouping of every dataset still without a domain."""
    datasets = {d.id: d for d in db.scalars(select(Dataset))}
    domains = {d.id: d for d in db.scalars(select(Domain))}
    graph = _graph(db)
    current = {dv.dataset_id: dv for dv in db.scalars(select(DatasetVersion).join(Dataset, Dataset.current_version_id == DatasetVersion.id))}
    assigned = {i: d.domain_id for i, d in datasets.items() if d.domain_id}

    # 1. a source with a domain gives it to its Bronze datasets
    for i in datasets:
        if i not in assigned:
            src = source_of(db, current.get(i))
            if src is not None and src.domain_id:
                assigned[i] = src.domain_id

    # 2. spread existing domains along the links (breadth first, so the closest domain wins)
    frontier = list(assigned)
    while frontier:
        nxt = []
        for i in frontier:
            for j in graph[i]:
                if j in datasets and j not in assigned:
                    assigned[j] = assigned[i]
                    nxt.append(j)
        frontier = nxt

    # 3. groups of linked datasets left without a domain → one new domain each
    proposals, seen = [], set()
    taken = {d.name.lower() for d in domains.values()}
    for i in sorted(datasets, key=lambda x: (LAYER_ORDER.get(datasets[x].layer, 9), datasets[x].name)):
        if i in assigned or i in seen:
            continue
        group, todo = [], [i]
        seen.add(i)
        while todo:
            cur = todo.pop()
            group.append(cur)
            for j in graph[cur]:
                if j in datasets and j not in assigned and j not in seen:
                    seen.add(j)
                    todo.append(j)
        members = [datasets[g] for g in group]
        sources = Counter(s.name for g in group if (s := source_of(db, current.get(g))) is not None)
        facts = [m for m in members if m.model_role == "fact"]
        if sources:
            base = sources.most_common(1)[0][0]
        elif facts:
            base = PREFIXES.sub("", sorted(facts, key=lambda m: m.name)[0].name)
        else:
            base = PREFIXES.sub("", min(members, key=lambda m: (LAYER_ORDER.get(m.layer, 9), m.name)).name)
        name, n = _humanize(base) or "Domain", 2
        candidate = name
        while candidate.lower() in taken:
            candidate, n = f"{name} {n}", n + 1
        taken.add(candidate.lower())
        proposals.append({"name": candidate, "datasets": sorted(group, key=lambda x: (LAYER_ORDER.get(datasets[x].layer, 9), datasets[x].name))})

    moves = [{"dataset_id": i, "qualified_name": datasets[i].qualified_name, "domain": domains[dom].name}
             for i, dom in assigned.items() if datasets[i].domain_id is None]
    plan = {"existing": sorted(moves, key=lambda m: (m["domain"], m["qualified_name"])),
            "new": [{"name": p["name"], "datasets": [datasets[i].qualified_name for i in p["datasets"]]} for p in proposals]}
    if apply:
        for m in moves:
            datasets[m["dataset_id"]].domain_id = assigned[m["dataset_id"]]
        for p in proposals:
            d = create(db, user, p["name"], description="Created by automatic organisation from the lineage of its datasets")
            for i in p["datasets"]:
                datasets[i].domain_id = d.id
        audit(db, actor=user, action="domain.organize", resource_type="domain", resource_id=None,
              details={"moved": len(moves), "created": [p["name"] for p in proposals]})
    return plan


# ── read ────────────────────────────────────────────────────────────────────
def listing(db: Session, user: User) -> list[dict]:
    """Every domain with what the user may see of it: datasets per layer, freshness and quality."""
    readable = [d for d in db.scalars(select(Dataset)) if can_read_dataset(user.role, d)]
    by_domain: dict[str | None, list[Dataset]] = defaultdict(list)
    for d in readable:
        by_domain[d.domain_id].append(d)
    sources = Counter(s.domain_id for s in db.scalars(select(DataSource)) if s.domain_id)
    out = []
    for d in db.scalars(select(Domain).order_by(func.lower(Domain.name))):
        out.append({**domain_out(d), **_stats(by_domain.get(d.id, [])), "sources": sources.get(d.id, 0)})
    return out


def _stats(items: list[Dataset]) -> dict:
    scores = [d.quality_score for d in items if d.quality_score is not None]
    updated = [d.last_updated_at for d in items if d.last_updated_at]
    return {"datasets": len(items), "layers": {lay: sum(1 for d in items if d.layer == lay) for lay in LAYER_ORDER},
            "last_updated_at": max(updated) if updated else None, "quality_score": round(sum(scores) / len(scores), 1) if scores else None,
            "rows": sum(d.row_count or 0 for d in items)}


def domain_out(d: Domain) -> dict:
    return {"id": d.id, "name": d.name, "description": d.description, "color": d.color, "owner_id": d.owner_id,
            "created_at": d.created_at, "updated_at": d.updated_at}


def sort_key(ds: Dataset) -> tuple:
    return (LAYER_ORDER.get(ds.layer, 9), ROLE_ORDER.get(ds.model_role or "", 3), ds.name)
