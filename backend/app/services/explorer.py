"""BI explorer: build charts on a Gold table the way BI tools do (dimensions, measures, filters), without writing SQL.

A Gold fact table is exposed as one "semantic model": its own measures and attributes, plus every column of the
dimensions it is linked to (star schema relationships), plus the parent dimensions of a snowflake. A request such as
"total by month, by city, only for the Laptops category" is turned into ONE read-only SQL statement:

    SELECT strftime(CAST(d2."date" AS DATE), '%Y-%m') AS "Order date (month)", COALESCE(d0."city", 'Unknown') AS "Customer city",
           sum(t."total") AS "Sum of total"
    FROM gold."fact_orders" AS t LEFT JOIN gold."dim_customers" AS d0 ON t."customer_key" = d0."customer_key" …
    WHERE COALESCE(d1."category_name", 'Unknown') IN ('Laptops') GROUP BY 1, 2 ORDER BY 1, 2 LIMIT 1000

That statement goes through the SQL Studio engine (static guard, dataset access rights of the user, sandbox, limits),
so the explorer can never read more than SQL Studio would, and the same SQL can be saved as a dashboard widget.
Every value typed by the user becomes a checked literal: field names come from the model, never from the request.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.models import Dataset, User
from app.processing.star import UNKNOWN_LABEL
from app.services.gold_views import ID_NAME, TIME_PART, aggregation_of, humanize, links_of, q
from app.services.sql_engine import analyze, execute

GRAINS = ("day", "week", "month", "quarter", "year")
AGGREGATIONS = ("sum", "avg", "min", "max", "median", "count", "count_distinct")
TEXT_AGGREGATIONS = ("count", "count_distinct")
OPERATORS = ("in", "not_in", "eq", "neq", "gt", "gte", "lt", "lte", "between", "contains", "is_null", "not_null")
NUMERIC = ("integer", "double")
DATES = ("date", "timestamp")
ROWS = "__rows"
MAX_DIMENSIONS, MAX_MEASURES, MAX_FILTERS, MAX_VALUES = 3, 6, 12, 500
DEFAULT_LIMIT, MAX_LIMIT = 1000, 5000
DATE_LITERAL = re.compile(r"^\d{4}-\d{2}-\d{2}$")
AGG_LABEL = {"sum": "Sum of", "avg": "Average", "min": "Min", "max": "Max", "median": "Median", "count": "Count of",
             "count_distinct": "Distinct"}


@dataclass
class Field:
    id: str
    label: str
    group: str
    type: str
    kind: str  # dimension | measure
    alias: str  # table alias in the SQL (t = the explored table)
    column: str
    default_aggregation: str | None = None

    def out(self) -> dict:
        return {"id": self.id, "label": self.label, "group": self.group, "type": self.type, "kind": self.kind,
                "default_aggregation": self.default_aggregation, "date": self.type in DATES}


@dataclass
class Model:
    ds: Dataset
    fields: dict[str, Field]
    joins: dict[str, tuple[str, str | None]]  # alias → (JOIN clause, alias it depends on)


def _visible(c: dict) -> bool:
    return not c.get("metadata") and not c["name"].startswith("_")


def model(db: Session, ds: Dataset) -> Model:
    if not ds.current_version:
        raise ValidationFailed(f"{ds.qualified_name} has no data yet")
    fields: dict[str, Field] = {}
    joins: dict[str, tuple[str, str | None]] = {}
    base = humanize(re.sub(r"^(fact_|dim_|mart_)", "", ds.name))
    links = links_of(db, ds)
    fks = {x.column for x in links}
    hidden = set(ds.primary_key or []) if ds.model_role == "dimension" else set()
    for c in ds.schema or []:
        name, typ = c["name"], c.get("type") or "string"
        if not _visible(c) or name in fks or name in hidden:
            continue
        measure = typ in NUMERIC and not ID_NAME.search(name) and not TIME_PART.match(name)
        fields[name] = Field(name, humanize(name), base, typ, "measure" if measure else "dimension", "t", name,
                             aggregation_of(name) if measure else None)

    def add_dimension(link, alias: str, prefix: str, group: str, depth: int) -> None:
        dim = link.dimension
        parents = links_of(db, dim) if depth == 0 else []
        parent_fks = {p.column for p in parents}
        for c in dim.schema or []:
            name, typ = c["name"], c.get("type") or "string"
            if not _visible(c) or name == link.key or name in parent_fks or (typ in NUMERIC and ID_NAME.search(name)):
                continue
            fid = f"{prefix}.{name}"
            fields[fid] = Field(fid, humanize(name), group, typ, "dimension", alias, name)
        for j, p in enumerate(parents):
            sub = f"{alias}_{j}"
            joins[sub] = (f"LEFT JOIN gold.{q(p.dimension.name)} AS {sub} ON {alias}.{q(p.column)} = {sub}.{q(p.key)}", alias)
            add_dimension(p, sub, f"{prefix}.{p.display}", f"{group} › {humanize(p.display)}", depth + 1)

    for i, link in enumerate(links):
        alias = f"d{i}"
        joins[alias] = (f"LEFT JOIN gold.{q(link.dimension.name)} AS {alias} ON t.{q(link.column)} = {alias}.{q(link.key)}", None)
        add_dimension(link, alias, link.display, humanize(link.display), 0)
    fields[ROWS] = Field(ROWS, "Rows", base, "integer", "measure", "t", "*", "count")
    return Model(ds, fields, joins)


def fields_out(m: Model) -> dict:
    groups: list[str] = []
    for f in m.fields.values():
        if f.group not in groups:
            groups.append(f.group)
    return {"dataset_id": m.ds.id, "dataset": m.ds.qualified_name, "role": m.ds.model_role, "groups": groups,
            "fields": [f.out() for f in m.fields.values()], "grains": list(GRAINS), "aggregations": list(AGGREGATIONS),
            "operators": list(OPERATORS), "max_limit": MAX_LIMIT}


# ── SQL building ────────────────────────────────────────────────────────────
def _field(m: Model, fid: str, where: str) -> Field:
    f = m.fields.get(fid or "")
    if f is None:
        raise ValidationFailed(f"Unknown field '{fid}' in {where}", details=[{"field": where, "message": "unknown field"}])
    return f


def _col(f: Field) -> str:
    return f"{f.alias}.{q(f.column)}"


def _dimension_expr(f: Field, grain: str | None) -> str:
    col = _col(f)
    if f.type in DATES and grain:
        day = f"CAST({col} AS DATE)"
        return {"day": f"strftime({day}, '%Y-%m-%d')",
                "week": f"strftime(date_trunc('week', {day}), '%Y-%m-%d')",
                "month": f"strftime({day}, '%Y-%m')",
                "quarter": f"CAST(year({day}) AS VARCHAR) || '-Q' || CAST(quarter({day}) AS VARCHAR)",
                "year": f"CAST(year({day}) AS VARCHAR)"}[grain]
    if f.type == "string":
        return f"COALESCE({col}, '{UNKNOWN_LABEL}')"
    return col


def _measure_expr(f: Field, agg: str) -> str:
    if f.id == ROWS:
        return "count(*)"
    col = _col(f)
    if agg == "count_distinct":
        return f"count(DISTINCT {col})"
    if agg in ("avg", "median") or (agg == "sum" and f.type == "double"):
        return f"round({agg}({col}), 2)"  # no binary floating-point noise in totals (0.1 + 0.2)
    return f"{agg}({col})"


def _text(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _literal(f: Field, value, where: str) -> str:
    if value is None:
        raise ValidationFailed(f"A value is missing in {where}", details=[{"field": where, "message": "value required"}])
    if f.type in NUMERIC:
        try:
            v = float(value)
        except (TypeError, ValueError) as exc:
            raise ValidationFailed(f"'{value}' is not a number ({f.label})", details=[{"field": where, "message": "not a number"}]) from exc
        if not math.isfinite(v):
            raise ValidationFailed(f"'{value}' is not a number ({f.label})", details=[{"field": where, "message": "not a number"}])
        return str(int(v)) if v.is_integer() and abs(v) < 2**53 else repr(v)
    if f.type in DATES:
        text = str(value)[:10]
        if not DATE_LITERAL.match(text):
            raise ValidationFailed(f"Dates are written YYYY-MM-DD ({f.label})", details=[{"field": where, "message": "not a date"}])
        return f"DATE '{text}'"
    if f.type == "boolean":
        if str(value).lower() not in ("true", "false", "1", "0"):
            raise ValidationFailed(f"'{value}' is not true or false ({f.label})", details=[{"field": where, "message": "not a boolean"}])
        return "true" if str(value).lower() in ("true", "1") else "false"
    text = str(value)
    if len(text) > 500:
        raise ValidationFailed("Filter values are limited to 500 characters", details=[{"field": where, "message": "too long"}])
    return _text(text)


def _filter_expr(f: Field, op: str, value, values, where: str) -> str:
    if op not in OPERATORS:
        raise ValidationFailed(f"Unknown filter operator '{op}'", details=[{"field": where, "message": "unknown operator"}])
    col = _col(f)
    if f.type in DATES:
        col = f"CAST({col} AS DATE)"
    elif f.type == "string":
        col = f"COALESCE({col}, '{UNKNOWN_LABEL}')"
    if op == "is_null":
        return f"{_col(f)} IS NULL"
    if op == "not_null":
        return f"{_col(f)} IS NOT NULL"
    if op in ("in", "not_in"):
        items = list(values or ([] if value is None else [value]))
        if not items:
            raise ValidationFailed(f"Choose at least one value for {f.label}", details=[{"field": where, "message": "no value"}])
        if len(items) > MAX_VALUES:
            raise ValidationFailed(f"At most {MAX_VALUES} values per filter", details=[{"field": where, "message": "too many values"}])
        return f"{col} {'NOT IN' if op == 'not_in' else 'IN'} ({', '.join(_literal(f, v, where) for v in items)})"
    if op == "between":
        pair = list(values or [])
        if len(pair) != 2:
            raise ValidationFailed(f"'between' needs two values ({f.label})", details=[{"field": where, "message": "two values"}])
        return f"{col} BETWEEN {_literal(f, pair[0], where)} AND {_literal(f, pair[1], where)}"
    if op == "contains":
        text = str(value or "")
        if not text or len(text) > 200:
            raise ValidationFailed(f"Type the text to look for ({f.label})", details=[{"field": where, "message": "text required"}])
        return f"contains(lower(CAST({_col(f)} AS VARCHAR)), {_text(text.lower())})"
    sign = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[op]
    return f"{col} {sign} {_literal(f, value, where)}"


def _unique(name: str, taken: set[str]) -> str:
    out, n = name, 2
    while out.lower() in taken:
        out, n = f"{name} ({n})", n + 1
    taken.add(out.lower())
    return out


def build(m: Model, spec: dict) -> dict:
    """Validate the request against the model and write the SQL. Returns the SQL and the output column names."""
    dims_in = list(spec.get("dimensions") or [])
    meas_in = list(spec.get("measures") or [])
    filters_in = list(spec.get("filters") or [])
    if not dims_in and not meas_in:
        raise ValidationFailed("Choose at least one dimension or one measure", details=[{"field": "dimensions", "message": "empty"}])
    if len(dims_in) > MAX_DIMENSIONS:
        raise ValidationFailed(f"At most {MAX_DIMENSIONS} dimensions (axis, colour and one more)", details=[{"field": "dimensions", "message": "too many"}])
    if len(meas_in) > MAX_MEASURES:
        raise ValidationFailed(f"At most {MAX_MEASURES} measures", details=[{"field": "measures", "message": "too many"}])
    if len(filters_in) > MAX_FILTERS:
        raise ValidationFailed(f"At most {MAX_FILTERS} filters", details=[{"field": "filters", "message": "too many"}])
    base = m.ds.name
    taken: set[str] = set()
    select, used, dim_names, meas_names, dim_dates = [], {"t"}, [], [], []
    for i, d in enumerate(dims_in):
        where = f"dimensions.{i}"
        f = _field(m, d.get("field"), where)
        if f.id == ROWS:
            raise ValidationFailed("'Rows' is a measure", details=[{"field": where, "message": "not a dimension"}])
        grain = d.get("grain") if f.type in DATES else None
        if grain is not None and grain not in GRAINS:
            raise ValidationFailed(f"Grain must be one of {', '.join(GRAINS)}", details=[{"field": f"{where}.grain", "message": "unknown"}])
        owner = f.group.split(" › ")[-1]
        label = f.label if f.alias == "t" or f.label.lower() == owner.lower() else f"{owner} {f.label.lower()}"
        name = _unique(f"{label} ({grain})" if grain else label, taken)
        select.append(f"{_dimension_expr(f, grain)} AS {q(name)}")
        used.add(f.alias)
        dim_names.append(name)
        dim_dates.append(f.type in DATES)
    for i, me in enumerate(meas_in):
        where = f"measures.{i}"
        f = _field(m, me.get("field"), where)
        agg = me.get("aggregation") or f.default_aggregation or ("count" if f.type not in NUMERIC else "sum")
        allowed = ("count",) if f.id == ROWS else AGGREGATIONS if f.type in NUMERIC else TEXT_AGGREGATIONS
        if agg not in allowed:
            raise ValidationFailed(f"{f.label}: aggregation must be one of {', '.join(allowed)}", details=[{"field": f"{where}.aggregation", "message": "not allowed"}])
        label = (me.get("label") or "").strip()[:60] or ("Rows" if f.id == ROWS else f"{AGG_LABEL[agg]} {f.label.lower()}")
        name = _unique(label, taken)
        select.append(f"{_measure_expr(f, agg)} AS {q(name)}")
        used.add(f.alias)
        meas_names.append(name)
    wheres = []
    for i, fl in enumerate(filters_in):
        where = f"filters.{i}"
        f = _field(m, fl.get("field"), where)
        if f.id == ROWS:
            raise ValidationFailed("Rows cannot be filtered", details=[{"field": where, "message": "not filterable"}])
        wheres.append(_filter_expr(f, fl.get("op") or "in", fl.get("value"), fl.get("values"), where))
        used.add(f.alias)

    # joins needed by the chosen fields, parents first
    needed: list[str] = []

    def need(alias: str) -> None:
        if alias == "t" or alias in needed:
            return
        parent = m.joins[alias][1]
        if parent:
            need(parent)
        needed.append(alias)

    for a in sorted(used):
        need(a)
    n_dims = len(dim_names)
    sort = spec.get("sort") or {}
    first: tuple[int, str] | None = None
    if sort.get("by") in dim_names + meas_names:
        first = ((dim_names + meas_names).index(sort["by"]) + 1, "ASC" if sort.get("direction") == "asc" else "DESC")
    elif meas_names and n_dims and not dim_dates[0]:
        first = (n_dims + 1, "DESC")  # categories: biggest first; dates: in time order
    order = [f"{first[0]} {first[1]} NULLS LAST"] if first else []
    order += [f"{i} ASC NULLS LAST" for i in range(1, n_dims + 1) if not first or i != first[0]]
    try:
        limit = int(spec.get("limit") or DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    limit = max(1, min(limit, MAX_LIMIT))
    sql = f"SELECT {', '.join(select)}\nFROM gold.{q(base)} AS t" if m.ds.layer == "gold" else f"SELECT {', '.join(select)}\nFROM {m.ds.layer}.{q(base)} AS t"
    for a in needed:
        sql += f"\n{m.joins[a][0]}"
    if wheres:
        sql += "\nWHERE " + "\n  AND ".join(wheres)
    if n_dims and meas_names:
        sql += "\nGROUP BY " + ", ".join(str(i) for i in range(1, n_dims + 1))
    elif n_dims:
        sql = sql.replace("SELECT ", "SELECT DISTINCT ", 1)
    if order and n_dims:
        sql += "\nORDER BY " + ", ".join(order)
    sql += f"\nLIMIT {limit}"
    return {"sql": sql, "dimensions": dim_names, "measures": meas_names, "limit": limit}


def run(db: Session, user: User, ds: Dataset, spec: dict) -> dict:
    m = model(db, ds)
    built = build(m, spec)
    # one row more than asked tells whether the limit cut the result; the SQL returned (and saved) keeps the real limit
    probe = built["sql"].rsplit("\nLIMIT ", 1)[0] + f"\nLIMIT {built['limit'] + 1}"
    res = execute(db, analyze(db, user.role, probe), max_rows=built["limit"])
    return {**built, "columns": res.columns, "rows": res.rows, "row_count": res.row_count, "truncated": res.truncated,
            "duration_ms": res.duration_ms, "datasets": res.datasets}


def values(db: Session, user: User, ds: Dataset, field_id: str, search: str | None = None, limit: int = 200) -> dict:
    """Distinct values of a field (to fill a filter), most frequent first."""
    m = model(db, ds)
    f = _field(m, field_id, "field")
    if f.id == ROWS:
        raise ValidationFailed("Rows has no values", details=[{"field": "field", "message": "not a dimension"}])
    expr = _dimension_expr(f, None)
    joins = []

    def need(alias: str) -> None:
        if alias == "t" or alias in joins:
            return
        if m.joins[alias][1]:
            need(m.joins[alias][1])
        joins.append(alias)

    need(f.alias)
    sql = f"SELECT {expr} AS value, count(*) AS n FROM {m.ds.layer}.{q(m.ds.name)} AS t " + " ".join(m.joins[a][0] for a in joins)
    if search:
        sql += f" WHERE contains(lower(CAST({_col(f)} AS VARCHAR)), {_text(search.lower()[:200])})"
    sql += f" GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {max(1, min(limit, 500))}"
    res = execute(db, analyze(db, user.role, sql), max_rows=500)
    return {"field": f.id, "values": [{"value": r[0], "count": r[1]} for r in res.rows], "truncated": len(res.rows) >= limit}
