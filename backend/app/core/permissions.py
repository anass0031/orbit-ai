"""Role → permission matrix for the three roles of the cahier des charges, and dataset access rules.

- admin          : everything, plus users and the audit log.
- data_engineer  : connects sources, runs ingestion, imports files, builds pipelines, defines quality rules and
                   manages dataset access rights; can also explore data in SQL Studio and ask the AI analyst.
- analyst        : explores data (SQL Studio, AI analyst), builds dashboards, schedules reports and data alerts,
                   documents datasets (glossary, column descriptions), trains / registers / uses ML models, handles
                   quality anomalies; reads everything else.
"""

ROLES = ("admin", "data_engineer", "analyst")

ROLE_LABELS = {
    "admin": "Administrator",
    "data_engineer": "Data Engineer",
    "analyst": "Analyst",
}

_READ = {"imports.read", "datasets.read", "pipelines.read", "runs.read", "quality.read",
         "sources.read", "ingestion.read", "streaming.read", "ml.read", "dashboards.read", "glossary.read"}
# analyst workspace, shared with engineers and admins
_EXPLORE = {"sql.run", "sql.save", "ai.use", "dashboards.write", "reports.write", "catalog.document"}
_ENGINEER = _READ | _EXPLORE | {"imports.write", "pipelines.write", "pipelines.run", "quality.write", "quality.run",
                                "quality.triage", "sources.write", "ingestion.run", "streaming.write", "datasets.access",
                                "domains.manage"}
_ANALYST = _READ | _EXPLORE | {"quality.triage", "ml.write", "ml.register"}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "admin": _ENGINEER | _ANALYST | {"users.manage", "audit.read"},
    "data_engineer": _ENGINEER,
    "analyst": _ANALYST,
}


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())


def permissions_for(role: str) -> list[str]:
    return sorted(ROLE_PERMISSIONS.get(role, set()))


def can_read_dataset(role: str, dataset) -> bool:
    """Admins read everything. A dataset with `allowed_roles` is limited to those roles. Otherwise analysts read Silver and
    Gold only (rule R4), and the other roles with datasets.read read everything.
    SQL Studio, ML, the AI analyst, dashboards, pipelines and the catalogue all use this rule."""
    if role == "admin":
        return True
    if dataset.allowed_roles:
        return role in dataset.allowed_roles
    if role == "analyst" and dataset.layer == "bronze":
        return False
    return has_permission(role, "datasets.read")
