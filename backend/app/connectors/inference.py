"""Schema inference helpers shared by connectors. Inferences are reported as *likely*, never certain."""
from __future__ import annotations

import re
from decimal import Decimal

import duckdb
import pandas as pd
import pyarrow as pa

from app.ingestion.schema import arrow_type_name


def columns_of(schema: pa.Schema) -> list[dict]:
    return [{"name": f.name, "type": arrow_type_name(f.type), "nullable": f.nullable} for f in schema]


def _jsonable(v):
    if v is None or isinstance(v, int | float | str | bool):
        return v
    if isinstance(v, Decimal):  # DECIMAL columns from database sources
        return float(v)
    return str(v)


def profile_table(table: pa.Table) -> list[dict]:
    """Per-column statistics via DuckDB SUMMARIZE (min, max, approximate distinct count, null %)."""
    if table.num_columns == 0:
        return []
    con = duckdb.connect()
    try:
        con.register("t", table)
        res = con.execute("SUMMARIZE t").fetchall()
        cols = [d[0] for d in con.description]
    finally:
        con.close()
    out = []
    for row in res:
        r = dict(zip(cols, row, strict=False))
        out.append({
            "name": r["column_name"],
            "min": _jsonable(r.get("min")),
            "max": _jsonable(r.get("max")),
            "distinct": int(r["approx_unique"]) if r.get("approx_unique") is not None else None,
            "null_pct": float(r["null_percentage"]) if r.get("null_percentage") is not None else None,
        })
    return out

ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
TS_NAME = re.compile(r"(date|time|_at$|_ts$|timestamp)", re.I)
SNAKE = re.compile(r"[^a-z0-9_]+")


def snake(name: str) -> str:
    s = SNAKE.sub("_", str(name).strip().lower()).strip("_")
    if not s:
        s = "column"
    if s[0].isdigit():
        s = f"c_{s}"
    return s[:63]


def coerce_dates(df: pd.DataFrame) -> list[str]:
    """Convert string columns whose values are all ISO dates/timestamps. Returns converted names."""
    converted = []
    for col in df.columns:
        s = df[col]
        if s.dtype != object:
            continue
        non_null = s.dropna().astype(str)
        if len(non_null) == 0:
            continue
        sample = non_null.head(500)
        if sample.map(lambda v: bool(ISO_DATE.match(v))).all():
            parsed = pd.to_datetime(s, errors="coerce", utc=False, format="mixed")
            if parsed.notna().sum() == len(non_null):
                df[col] = parsed
                converted.append(col)
    return converted


def dataframe_to_arrow(df: pd.DataFrame) -> pa.Table:
    # object columns with mixed python types → string to keep Parquet happy
    for col in df.columns:
        if df[col].dtype == object:
            types = {type(v) for v in df[col].dropna().head(1000)}
            if len(types) > 1 or (types and not types <= {str}):
                df[col] = df[col].map(lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))
    return pa.Table.from_pandas(df, preserve_index=False)


def _cell(v):
    """JSON-safe sample value (sample rows are stored as JSON metadata)."""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    return v.isoformat() if hasattr(v, "isoformat") else v


def infer(table: pa.Table, sample_size: int = 50, extra_warnings: list[str] | None = None) -> dict:
    warnings = list(extra_warnings or [])
    df = table.slice(0, 20000).to_pandas()
    n = len(df)
    pk, ts = [], []
    for f in table.schema:
        col = df[f.name] if f.name in df else None
        if col is None:
            continue
        nulls = int(col.isna().sum())
        if n and nulls == n:
            warnings.append(f"Column '{f.name}' is entirely null in the sample — type could not be inferred.")
        elif n and nulls / n > 0.2:
            warnings.append(f"Column '{f.name}' is {nulls / n:.0%} null in the sample.")
        if snake(f.name) != f.name:
            warnings.append(f"Column '{f.name}' will be renamed to '{snake(f.name)}' in the lakehouse (field mapping).")
        if pa.types.is_string(f.type) and n:
            nn = col.dropna().astype(str)
            numeric_like = nn.str.fullmatch(r"-?\d+(\.\d+)?").mean() if len(nn) else 0
            if 0.5 < numeric_like < 1:
                warnings.append(f"Column '{f.name}' looks numeric ({numeric_like:.0%} of values) but has non-numeric values; kept as string.")
        if pa.types.is_timestamp(f.type) or pa.types.is_date(f.type):
            ts.append(f.name)
        elif TS_NAME.search(f.name) and pa.types.is_string(f.type):
            warnings.append(f"Column '{f.name}' looks like a timestamp by name but values are not ISO dates; kept as string.")
        if (f.name.lower() == "id" or f.name.lower().endswith("_id")) and n and nulls == 0 and col.is_unique and not pk:
            pk.append(f.name)
    sample = df.head(sample_size).astype(object).where(pd.notna(df.head(sample_size)), None)
    rows = [{k: _cell(v) for k, v in r.items()} for r in sample.to_dict("records")]
    return {
        "schema": columns_of(table.schema),
        "sample_rows": rows,
        "warnings": warnings,
        "primary_key": pk,
        "timestamp_columns": ts,
        "profile": profile_table(table.slice(0, 50000)),
        "row_estimate": table.num_rows,
    }
