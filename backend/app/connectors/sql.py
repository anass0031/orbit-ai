"""Relational database connectors: PostgreSQL and MySQL.

Safety rules:
- Sessions are read-only (the driver and the server both refuse writes) and have a statement timeout.
- Table and column names are only used after they are found in the source's own catalogue
  (information_schema), and they are quoted. The watermark value is always a bound parameter.
- Column types come from the database catalogue, not from guessing, so every incremental run
  produces the same Arrow schema (even an empty one).
"""
from __future__ import annotations

import datetime as dt
import json
import uuid
from abc import abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import pyarrow as pa

from app.connectors.base import ConfigField, Connector, ConnectorError, DataError, DiscoveredObject, ReadResult
from app.connectors.inference import infer

CONNECT_TIMEOUT_S = 10
STATEMENT_TIMEOUT_S = 300
DISCOVERY_SAMPLE_ROWS = 500
FETCH_BATCH = 5_000
MAX_TABLES = 200
EXACT_COUNT_BELOW = 1_000_000  # use COUNT(*) when the planner estimate is unknown or small


@dataclass
class Column:
    name: str
    source_type: str
    nullable: bool
    precision: int | None = None
    scale: int | None = None


def _csv_list(value: Any) -> list[str]:
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


class SqlConnector(Connector):
    """Shared logic. Subclasses supply the driver, catalogue queries, quoting and the type map."""

    category = "databases"
    modes = ["full", "incremental", "scheduled"]
    capabilities = ["connection_test", "schema_discovery", "real_primary_keys", "incremental_watermark", "read_only_session"]
    engine_label: str = ""

    # ── driver hooks ─────────────────────────────────────────────────────
    @abstractmethod
    def _connect(self) -> Any: ...

    @abstractmethod
    def _classify(self, exc: Exception) -> ConnectorError: ...

    @abstractmethod
    def _quote(self, ident: str) -> str: ...

    @abstractmethod
    def _version(self, cur) -> str: ...

    @abstractmethod
    def _list_tables(self, cur) -> list[tuple[str, str, str]]:
        """[(schema, table, 'table' | 'view')] visible to this user."""

    @abstractmethod
    def _columns(self, cur, schema: str, table: str) -> list[Column]: ...

    @abstractmethod
    def _primary_key(self, cur, schema: str, table: str) -> list[str]: ...

    @abstractmethod
    def _row_estimate(self, cur, schema: str, table: str) -> int | None: ...

    @abstractmethod
    def _arrow_type(self, col: Column) -> pa.DataType: ...

    def _object_name(self, schema: str, table: str) -> str:
        return f"{schema}.{table}"

    def _open_cursor(self, conn, name: str):
        """Cursor used for the full read. Subclasses return a server-side (streaming) cursor."""
        return conn.cursor()

    # ── helpers ──────────────────────────────────────────────────────────
    def validate(self) -> list[dict]:
        errors = super().validate()
        port = self.config.get("port")
        if port not in (None, "") and not errors:
            try:
                if not 1 <= int(port) <= 65535:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append({"field": "port", "message": "Port must be between 1 and 65535"})
        return errors

    @contextmanager
    def _session(self) -> Iterator[Any]:
        try:
            conn = self._connect()
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001 - driver errors become readable connector errors
            raise self._classify(exc) from exc
        try:
            yield conn
        except ConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise self._classify(exc) from exc
        finally:
            try:
                conn.rollback()  # read-only anyway; never leave a transaction open
            except Exception:  # noqa: BLE001
                pass
            conn.close()

    def _filtered_tables(self, cur) -> list[tuple[str, str, str]]:
        tables = self._list_tables(cur)
        only = {t.lower() for t in _csv_list(self.config.get("table_filter"))}
        if only:
            tables = [t for t in tables if t[1].lower() in only or self._object_name(t[0], t[1]).lower() in only]
        return tables[:MAX_TABLES]

    def _resolve(self, cur, object_name: str) -> tuple[str, str, str]:
        """Find the object in the catalogue. Anything not listed there never reaches a SQL string."""
        for schema, table, kind in self._list_tables(cur):
            if self._object_name(schema, table) == object_name:
                return schema, table, kind
        raise DataError(f"Table '{object_name}' was not found or is not readable by this user")

    def _qualified(self, schema: str, table: str) -> str:
        return f"{self._quote(schema)}.{self._quote(table)}"

    # ── value conversion (DB-API rows → Arrow with the catalogue types) ──
    @staticmethod
    def _plain(v: Any, t: pa.DataType) -> Any:
        if v is None:
            return None
        if pa.types.is_timestamp(t) and isinstance(v, dt.datetime) and v.tzinfo is not None:
            return v.astimezone(dt.UTC).replace(tzinfo=None)  # stored as naive UTC
        if pa.types.is_integer(t) and isinstance(v, (bytes, bytearray)):
            return int.from_bytes(v, "big")  # MySQL BIT
        if pa.types.is_floating(t) and isinstance(v, Decimal):
            return float(v)
        if pa.types.is_binary(t) and isinstance(v, memoryview):
            return v.tobytes()
        if pa.types.is_string(t) and not isinstance(v, str):
            if isinstance(v, (dict, list)):
                return json.dumps(v, default=str)
            if isinstance(v, (bytes, bytearray, memoryview)):
                return bytes(v).hex()
            return str(v)
        return v

    def _to_table(self, columns: list[Column], rows: list[tuple], notes: list[str] | None = None) -> pa.Table:
        arrays, fields = [], []
        for i, col in enumerate(columns):
            t = self._arrow_type(col)
            values = [self._plain(r[i], t) for r in rows]
            try:
                arr = pa.array(values, type=t)
            except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError, ValueError):
                t = pa.string()
                arr = pa.array([None if v is None else str(v) for v in values], type=t)
                if notes is not None:
                    notes.append(f"Column '{col.name}' ({col.source_type}) did not fit its mapped type; stored as text.")
            arrays.append(arr)
            fields.append(pa.field(col.name, t, nullable=True))
        return pa.Table.from_arrays(arrays, schema=pa.schema(fields))

    def _parse_watermark(self, col: Column, value: str) -> Any:
        t = self._arrow_type(col)
        try:
            if pa.types.is_timestamp(t):
                parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
                return parsed.astimezone(dt.UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
            if pa.types.is_date(t):
                return dt.date.fromisoformat(value[:10])
            if pa.types.is_integer(t):
                return int(value)
            if pa.types.is_decimal(t) or pa.types.is_floating(t):
                return Decimal(value)
        except (ValueError, InvalidOperation) as exc:
            raise DataError(f"Stored watermark '{value}' is not a valid {col.source_type} value") from exc
        return value

    @staticmethod
    def _watermark_text(v: Any) -> str:
        if isinstance(v, (dt.datetime, dt.date)):
            return v.isoformat()
        return str(v)

    # ── Connector interface ──────────────────────────────────────────────
    def test(self) -> str:
        with self._session() as conn:
            cur = conn.cursor()
            version = self._version(cur)
            tables = self._filtered_tables(cur)
        where = self._scope_label()
        if not tables:
            raise ConnectorError(
                f"Connected to {version}, but no tables or views are visible in {where}. "
                "Check the schema / table filter and that the user has SELECT privileges.", retryable=False)
        return (f"Connected to {version} · {len(tables)} table(s)/view(s) visible in {where} · "
                "read-only session")

    def _scope_label(self) -> str:
        return f"database '{self.config.get('database')}'"

    def discover(self, sample_size: int = 50) -> list[DiscoveredObject]:
        out: list[DiscoveredObject] = []
        with self._session() as conn:
            cur = conn.cursor()
            for schema, table, kind in self._filtered_tables(cur):
                cols = self._columns(cur, schema, table)
                if not cols:
                    continue
                select_list = ", ".join(self._quote(c.name) for c in cols)
                cur.execute(f"SELECT {select_list} FROM {self._qualified(schema, table)} LIMIT {DISCOVERY_SAMPLE_ROWS}")
                notes: list[str] = []
                sample = self._to_table(cols, cur.fetchall(), notes)
                meta = infer(sample, sample_size, notes)
                by_name = {c.name: c for c in cols}
                for c in meta["schema"]:  # keep the declared type and nullability next to the Arrow type
                    src = by_name.get(c["name"])
                    if src:
                        c["source_type"] = src.source_type
                        c["nullable"] = src.nullable
                pk = self._primary_key(cur, schema, table)
                if pk:
                    meta["primary_key"] = pk
                    for c in meta["schema"]:
                        if c["name"] in pk:
                            c["primary_key"] = True  # declared in the database, not inferred
                else:
                    meta["warnings"].append("No primary key declared in the database; the key shown (if any) is inferred from the sample.")
                meta["row_estimate"] = self._row_estimate(cur, schema, table)
                if kind == "view":
                    meta["warnings"].append("This is a view: it is re-computed by the source database on each read.")
                out.append(DiscoveredObject(name=self._object_name(schema, table), object_type=kind, **meta))
        return out

    def read(self, object_name: str, *, watermark_column: str | None = None, watermark_value: str | None = None,
             limit: int | None = None) -> ReadResult:
        notes: list[str] = []
        with self._session() as conn:
            cur = conn.cursor()
            schema, table, _ = self._resolve(cur, object_name)
            cols = self._columns(cur, schema, table)
            by_name = {c.name: c for c in cols}
            sql = f"SELECT {', '.join(self._quote(c.name) for c in cols)} FROM {self._qualified(schema, table)}"
            params: list[Any] = []
            wm_idx = None
            if watermark_column:
                wc = by_name.get(watermark_column)
                if wc is None:
                    raise DataError(f"Watermark column '{watermark_column}' no longer exists in {object_name}")
                wm_idx = cols.index(wc)
                if watermark_value is not None:
                    sql += f" WHERE {self._quote(wc.name)} > %s"
                    params.append(self._parse_watermark(wc, watermark_value))
                sql += f" ORDER BY {self._quote(wc.name)}"
            if limit:
                sql += f" LIMIT {int(limit)}"
            cur.close()

            stream = self._open_cursor(conn, f"orbit_{uuid.uuid4().hex[:12]}")
            stream.execute(sql, params or None)
            rows: list[tuple] = []
            while True:
                batch = stream.fetchmany(FETCH_BATCH)
                if not batch:
                    break
                rows.extend(batch)
            stream.close()

        table_out = self._to_table(cols, rows, notes)
        wm_max = None
        if wm_idx is not None:
            values = [r[wm_idx] for r in rows if r[wm_idx] is not None]
            if values:
                wm_max = self._watermark_text(self._plain(max(values), self._arrow_type(cols[wm_idx])))
            nulls = len(rows) - len(values)
            if nulls and watermark_value is None:
                notes.append(f"{nulls} row(s) have no value in '{watermark_column}'; later runs will not pick them up again.")
        return ReadResult(table=table_out, watermark_max=wm_max, notes=notes)


# ── PostgreSQL ────────────────────────────────────────────────────────────
class PostgresConnector(SqlConnector):
    type = "postgres"
    label = "PostgreSQL"
    engine_label = "PostgreSQL"
    description = ("Ingest tables and views from PostgreSQL. Full or incremental (watermark) loads, read-only "
                   "session, real column types and primary keys from the catalogue.")
    fields = [
        ConfigField("host", "Host", placeholder="localhost",
                    help="From the Docker stack use demo-source-db (port 5432); from your PC use localhost (port 5434)."),
        ConfigField("port", "Port", type="number", required=False, default=5432),
        ConfigField("database", "Database", placeholder="shop"),
        ConfigField("username", "Username", placeholder="shop_reader"),
        ConfigField("password", "Password", type="password", secret=True),
        ConfigField("schemas", "Schemas", required=False, default="public", help="Comma-separated list of schemas to scan."),
        ConfigField("table_filter", "Only these tables", required=False, placeholder="orders, customers",
                    help="Optional comma-separated list. Leave empty to discover every readable table (max 200)."),
        ConfigField("sslmode", "SSL mode", type="select", required=False, default="prefer",
                    options=["disable", "prefer", "require", "verify-full"]),
    ]

    def _connect(self):
        import psycopg

        conn = psycopg.connect(
            host=self.config.get("host"), port=int(self.value("port", 5432)), dbname=self.config.get("database"),
            user=self.config.get("username"), password=self.secrets.get("password"),
            connect_timeout=CONNECT_TIMEOUT_S, sslmode=self.value("sslmode", "prefer"), application_name="orbit-ai",
            options=f"-c statement_timeout={STATEMENT_TIMEOUT_S * 1000} -c default_transaction_read_only=on",
        )
        conn.read_only = True
        return conn

    def _open_cursor(self, conn, name: str):
        return conn.cursor(name=name)  # server-side cursor: rows are streamed, not loaded at once by the server

    def _classify(self, exc: Exception) -> ConnectorError:
        msg = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        low = msg.lower()
        if "password authentication failed" in low or "no password supplied" in low:
            return ConnectorError(f"Authentication failed for user '{self.config.get('username')}' — check the username and password.", retryable=False)
        if "does not exist" in low and "database" in low:
            return ConnectorError(f"Database '{self.config.get('database')}' does not exist on this server.", retryable=False)
        if "permission denied" in low:
            return ConnectorError(f"Permission denied: {msg}", retryable=False)
        if "read-only transaction" in low:
            return ConnectorError("The source session is read-only; ORBIT never writes to source databases.", retryable=False)
        if "statement timeout" in low or "canceling statement" in low:
            return ConnectorError(f"Query exceeded the {STATEMENT_TIMEOUT_S}s statement timeout.", retryable=True)
        if any(k in low for k in ("could not translate host", "connection refused", "timeout expired", "no route", "connection timed out", "name or service not known")):
            return ConnectorError(f"Cannot reach {self.config.get('host')}:{self.value('port', 5432)} — {msg}. Check host, port and network.", retryable=True)
        return ConnectorError(f"PostgreSQL error: {msg}", retryable=True)

    def _quote(self, ident: str) -> str:
        return '"' + ident.replace('"', '""') + '"'

    def _version(self, cur) -> str:
        cur.execute("SHOW server_version")
        return f"PostgreSQL {cur.fetchone()[0].split()[0]}"

    def _schemas(self) -> list[str]:
        return _csv_list(self.value("schemas", "public")) or ["public"]

    def _scope_label(self) -> str:
        return f"schema(s) {', '.join(self._schemas())} of database '{self.config.get('database')}'"

    def _list_tables(self, cur) -> list[tuple[str, str, str]]:
        cur.execute(
            "SELECT table_schema, table_name, table_type FROM information_schema.tables "
            "WHERE table_schema = ANY(%s) AND table_type IN ('BASE TABLE', 'VIEW') ORDER BY table_schema, table_name",
            (self._schemas(),))
        return [(s, t, "view" if k == "VIEW" else "table") for s, t, k in cur.fetchall()]

    def _columns(self, cur, schema: str, table: str) -> list[Column]:
        cur.execute(
            "SELECT column_name, data_type, is_nullable, numeric_precision, numeric_scale FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position", (schema, table))
        return [Column(n, t, nl == "YES", p, s) for n, t, nl, p, s in cur.fetchall()]

    def _primary_key(self, cur, schema: str, table: str) -> list[str]:
        cur.execute(
            "SELECT kcu.column_name FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
            " AND tc.table_schema = kcu.table_schema AND tc.table_name = kcu.table_name "
            "WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s AND tc.table_name = %s "
            "ORDER BY kcu.ordinal_position", (schema, table))
        return [r[0] for r in cur.fetchall()]

    def _row_estimate(self, cur, schema: str, table: str) -> int | None:
        cur.execute("SELECT c.reltuples::bigint FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = %s AND c.relname = %s", (schema, table))
        row = cur.fetchone()
        est = int(row[0]) if row and row[0] is not None else -1
        if est < EXACT_COUNT_BELOW:  # -1 = never analysed
            cur.execute(f"SELECT COUNT(*) FROM {self._qualified(schema, table)}")
            return int(cur.fetchone()[0])
        return est

    def _arrow_type(self, col: Column) -> pa.DataType:
        t = col.source_type.lower()
        if t in ("smallint", "integer", "bigint"):
            return pa.int64()
        if t in ("numeric", "decimal"):
            if col.precision and 1 <= col.precision <= 38:
                return pa.decimal128(col.precision, col.scale or 0)
            return pa.float64()
        if t in ("real", "double precision"):
            return pa.float64()
        if t == "boolean":
            return pa.bool_()
        if t == "date":
            return pa.date32()
        if t.startswith("timestamp"):
            return pa.timestamp("us")
        if t == "bytea":
            return pa.binary()
        return pa.string()  # text, varchar, uuid, json, arrays, enums, time, interval…


# ── MySQL ─────────────────────────────────────────────────────────────────
class MySQLConnector(SqlConnector):
    type = "mysql"
    label = "MySQL"
    engine_label = "MySQL"
    description = ("Ingest tables and views from MySQL or MariaDB. Full or incremental (watermark) loads, read-only "
                   "session, column types and primary keys from information_schema.")
    fields = [
        ConfigField("host", "Host", placeholder="localhost",
                    help="Demo container (docker compose --profile extras): mysql-source:3306 from Docker, localhost:3307 from your PC."),
        ConfigField("port", "Port", type="number", required=False, default=3306),
        ConfigField("database", "Database", placeholder="inventory"),
        ConfigField("username", "Username", placeholder="inventory_reader"),
        ConfigField("password", "Password", type="password", secret=True),
        ConfigField("table_filter", "Only these tables", required=False, placeholder="stock_levels",
                    help="Optional comma-separated list. Leave empty to discover every readable table (max 200)."),
        ConfigField("ssl", "Encrypt with TLS", type="boolean", required=False, default=False,
                    help="Encrypts the connection; the server certificate is not verified."),
    ]

    def _connect(self):
        import pymysql

        kwargs: dict[str, Any] = dict(
            host=self.config.get("host"), port=int(self.value("port", 3306)), user=self.config.get("username"),
            password=self.secrets.get("password") or "", database=self.config.get("database"),
            connect_timeout=CONNECT_TIMEOUT_S, read_timeout=STATEMENT_TIMEOUT_S, charset="utf8mb4", autocommit=False,
        )
        if str(self.value("ssl", False)).lower() == "true":
            kwargs["ssl"] = {"check_hostname": False}
        conn = pymysql.connect(**kwargs)
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            try:
                cur.execute(f"SET SESSION max_execution_time = {STATEMENT_TIMEOUT_S * 1000}")
            except Exception:  # noqa: BLE001 - MariaDB has no max_execution_time; read_timeout still applies
                pass
        return conn

    def _open_cursor(self, conn, name: str):
        import pymysql.cursors

        return conn.cursor(pymysql.cursors.SSCursor)  # unbuffered: rows are streamed from the server

    def _classify(self, exc: Exception) -> ConnectorError:
        code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        msg = str(exc.args[1]) if len(exc.args) > 1 else str(exc)
        if code == 1045:
            return ConnectorError(f"Authentication failed for user '{self.config.get('username')}' — check the username and password.", retryable=False)
        if code == 1049:
            return ConnectorError(f"Database '{self.config.get('database')}' does not exist on this server.", retryable=False)
        if code in (1142, 1044):
            return ConnectorError(f"Permission denied: {msg}", retryable=False)
        if code == 1792:
            return ConnectorError("The source session is read-only; ORBIT never writes to source databases.", retryable=False)
        if code in (2002, 2003, 2005, 2013):
            return ConnectorError(f"Cannot reach {self.config.get('host')}:{self.value('port', 3306)} — {msg}. Check host, port and network.", retryable=True)
        return ConnectorError(f"MySQL error: {msg}", retryable=True)

    def _quote(self, ident: str) -> str:
        return "`" + ident.replace("`", "``") + "`"

    def _version(self, cur) -> str:
        cur.execute("SELECT VERSION()")
        v = str(cur.fetchone()[0])
        return f"{'MariaDB' if 'mariadb' in v.lower() else 'MySQL'} {v.split('-')[0]}"

    def _object_name(self, schema: str, table: str) -> str:
        return table  # the database is fixed by the connection

    def _list_tables(self, cur) -> list[tuple[str, str, str]]:
        cur.execute("SELECT table_schema, table_name, table_type FROM information_schema.tables "
                    "WHERE table_schema = DATABASE() AND table_type IN ('BASE TABLE', 'VIEW') ORDER BY table_name")
        return [(s, t, "view" if k == "VIEW" else "table") for s, t, k in cur.fetchall()]

    def _columns(self, cur, schema: str, table: str) -> list[Column]:
        cur.execute("SELECT column_name, data_type, is_nullable, numeric_precision, numeric_scale "
                    "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
                    (schema, table))
        return [Column(n, t, nl == "YES", p, s) for n, t, nl, p, s in cur.fetchall()]

    def _primary_key(self, cur, schema: str, table: str) -> list[str]:
        cur.execute("SELECT column_name FROM information_schema.key_column_usage WHERE table_schema = %s "
                    "AND table_name = %s AND constraint_name = 'PRIMARY' ORDER BY ordinal_position", (schema, table))
        return [r[0] for r in cur.fetchall()]

    def _row_estimate(self, cur, schema: str, table: str) -> int | None:
        cur.execute("SELECT table_rows FROM information_schema.tables WHERE table_schema = %s AND table_name = %s",
                    (schema, table))
        row = cur.fetchone()
        est = int(row[0]) if row and row[0] is not None else -1
        if est < EXACT_COUNT_BELOW:  # InnoDB estimates are rough; count small tables exactly
            cur.execute(f"SELECT COUNT(*) FROM {self._qualified(schema, table)}")
            return int(cur.fetchone()[0])
        return est

    def _arrow_type(self, col: Column) -> pa.DataType:
        t = col.source_type.lower()
        if t in ("tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year", "bit"):
            return pa.int64()
        if t in ("decimal", "numeric"):
            if col.precision and 1 <= col.precision <= 38:
                return pa.decimal128(col.precision, col.scale or 0)
            return pa.float64()
        if t in ("float", "double", "real"):
            return pa.float64()
        if t == "date":
            return pa.date32()
        if t in ("datetime", "timestamp"):
            return pa.timestamp("us")
        if t in ("binary", "varbinary", "blob", "tinyblob", "mediumblob", "longblob"):
            return pa.binary()
        return pa.string()  # char, varchar, text, enum, set, json, time…
