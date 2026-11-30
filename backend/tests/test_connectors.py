"""Week 5: PostgreSQL, MySQL and REST API connectors — test, discover, full / incremental / scheduled ingestion.

The REST tests run the demo API (infrastructure/demo-rest-api/server.py) on a local port. The database
tests use the Docker demo sources and are skipped when those containers are not running:
  docker compose up -d demo-source-db mysql-source
"""
import datetime as dt
import os
import sys
import threading
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infrastructure" / "demo-rest-api"))
import server as demo_api  # noqa: E402

from app.connectors.base import ConnectorError, DataError  # noqa: E402
from app.connectors.rest import RestApiConnector  # noqa: E402
from app.connectors.sql import MySQLConnector, PostgresConnector  # noqa: E402
from app.core.security import MASK  # noqa: E402

TOKEN = "test-token"


def env(key: str, default: str | None = None) -> str | None:
    if key in os.environ:
        return os.environ[key]
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


# ── fixtures ──────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def rest_base():
    srv = demo_api.make_server(0, token=TOKEN, host="127.0.0.1")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    original = list(demo_api.TICKETS)
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    demo_api.TICKETS[:] = original
    srv.shutdown()


def rest_config(base: str, **over) -> dict:
    return {"base_url": base, "endpoints": "/api/tickets\n/api/agents\n/api/events", "auth_type": "bearer",
            "pagination": "page", "page_param": "page", "page_size_param": "limit", "page_size": 100,
            "credential": TOKEN, **over}


@pytest.fixture(scope="module")
def pg_config():
    cfg = {"host": "localhost", "port": int(env("DEMO_SOURCE_HOST_PORT", "5434")), "database": "shop",
           "username": "shop_reader", "password": env("DEMO_SOURCE_DB_PASSWORD", "")}
    try:
        PostgresConnector({k: v for k, v in cfg.items() if k != "password"}, {"password": cfg["password"]}).test()
    except ConnectorError as exc:
        pytest.skip(f"demo Postgres not reachable: {exc}")
    return cfg


@pytest.fixture(scope="module")
def mysql_config():
    cfg = {"host": "127.0.0.1", "port": int(env("MYSQL_HOST_PORT", "3307")), "database": "inventory",
           "username": "inventory_reader", "password": env("DEMO_SOURCE_DB_PASSWORD", "")}
    try:
        MySQLConnector({k: v for k, v in cfg.items() if k != "password"}, {"password": cfg["password"]}).test()
    except ConnectorError as exc:
        pytest.skip(f"demo MySQL not reachable: {exc}")
    return cfg


def pg_admin(cfg):
    """Direct (writable) connection used only by tests to prepare data in the demo database."""
    import psycopg

    return psycopg.connect(host=cfg["host"], port=cfg["port"], dbname=cfg["database"], user=cfg["username"],
                           password=cfg["password"], autocommit=True)


# ── helpers ───────────────────────────────────────────────────────────────
def connect(client, headers, name, connector_type, config):
    """Create → test → discover → activate. Returns (source, objects)."""
    r = client.post("/api/v1/sources", headers=headers, json={"name": name, "connector_type": connector_type, "config": config})
    assert r.status_code == 201, r.text
    src = r.json()
    t = client.post(f"/api/v1/sources/{src['id']}/test", headers=headers).json()
    assert t["ok"], t["message"]
    objs = client.post(f"/api/v1/sources/{src['id']}/discover", headers=headers).json()
    assert client.post(f"/api/v1/sources/{src['id']}/activate", headers=headers).status_code == 200
    return src, objs


def job(client, headers, src, obj, **body):
    r = client.post("/api/v1/ingestion-jobs", headers=headers, json={"source_id": src["id"], "source_object_id": obj["id"], **body})
    assert r.status_code == 201, r.text
    return r.json()


def run_of(client, headers, res):
    run = client.get(f"/api/v1/ingestion-runs/{res['run']['id'] if 'run' in res else res['id']}", headers=headers).json()
    assert run["status"] == "succeeded", (run["error_message"], run["logs"][-3:])
    return run


def rerun(client, headers, job_id):
    r = client.post(f"/api/v1/ingestion-jobs/{job_id}/run", headers=headers)
    assert r.status_code == 202, r.text
    return run_of(client, headers, r.json())


def bronze(client, headers, name):
    return next(d for d in client.get("/api/v1/datasets?layer=bronze", headers=headers).json() if d["name"] == name)


def preview_rows(client, headers, dataset_id):
    return client.get(f"/api/v1/datasets/{dataset_id}/preview?limit=500", headers=headers).json()["rows"]


def obj_named(objs, name):
    return next(o for o in objs if o["name"] == name)


# ── catalogue ─────────────────────────────────────────────────────────────
def test_connector_catalogue(client, analyst):
    cat = {c["type"]: c for c in client.get("/api/v1/connectors", headers=analyst).json()}
    assert set(cat) == {"postgres", "mysql", "rest_api", "kafka"}
    for t in ("postgres", "mysql", "rest_api"):
        assert cat[t]["fields"] and "incremental" in cat[t]["modes"], t
    cred = next(f for f in cat["rest_api"]["fields"] if f["name"] == "credential")
    assert cred["secret"] and cred["show_if"] == {"field": "auth_type", "values": ["bearer", "api_key", "basic"]}
    assert cat["kafka"]["modes"] == ["streaming"]


def test_analyst_cannot_create_sources_or_jobs(client, analyst):
    r = client.post("/api/v1/sources", headers=analyst, json={"name": "x", "connector_type": "postgres", "config": {}})
    assert r.status_code == 403
    assert client.post("/api/v1/ingestion-jobs", headers=analyst, json={"source_id": "x"}).status_code == 403
    assert client.get("/api/v1/sources", headers=analyst).status_code == 200


# ── REST API ──────────────────────────────────────────────────────────────
def test_rest_validation_auth_and_blocked_hosts(client, engineer, rest_base):
    base = rest_config(rest_base)
    no_cred = {k: v for k, v in base.items() if k != "credential"}
    r = client.post("/api/v1/sources", headers=engineer, json={"name": "API no cred", "connector_type": "rest_api", "config": no_cred})
    assert r.status_code == 422 and any(d["field"] == "credential" for d in r.json()["error"]["details"])
    # credential is not required (hidden) when auth is none
    r = client.post("/api/v1/sources", headers=engineer, json={"name": "API open", "connector_type": "rest_api",
                                                               "config": {**no_cred, "auth_type": "none"}})
    assert r.status_code == 201
    r = client.post("/api/v1/sources", headers=engineer, json={"name": "API ftp", "connector_type": "rest_api",
                                                               "config": {**base, "base_url": "ftp://x"}})
    assert r.status_code == 422 and any(d["field"] == "base_url" for d in r.json()["error"]["details"])

    wrong = client.post("/api/v1/sources", headers=engineer, json={"name": "API wrong token", "connector_type": "rest_api",
                                                                   "config": {**base, "credential": "nope"}}).json()
    t = client.post(f"/api/v1/sources/{wrong['id']}/test", headers=engineer).json()
    assert not t["ok"] and "401" in t["message"]
    assert client.post(f"/api/v1/sources/{wrong['id']}/activate", headers=engineer).status_code == 422
    assert client.get(f"/api/v1/sources/{wrong['id']}", headers=engineer).json()["config"]["credential"] == MASK

    meta = client.post("/api/v1/sources", headers=engineer, json={"name": "API metadata", "connector_type": "rest_api",
                                                                  "config": {**base, "base_url": "http://169.254.169.254"}}).json()
    t = client.post(f"/api/v1/sources/{meta['id']}/test", headers=engineer).json()
    assert not t["ok"] and "link-local" in t["message"]


def test_rest_full_ingest_paginates_and_flattens(client, engineer, rest_base):
    # records_path applies to wrapped responses; /api/agents returns a bare array and must still work
    cfg = rest_config(rest_base, records_path="data", endpoints="/api/tickets\n/api/agents\n/api/events\n/api/missing")
    src, objs = connect(client, engineer, "Support desk", "rest_api", cfg)
    assert {o["name"] for o in objs} == {"/api/tickets", "/api/agents", "/api/events", "/api/missing"}
    assert obj_named(objs, "/api/agents")["schema"]
    missing = obj_named(objs, "/api/missing")  # one broken endpoint does not hide the others
    assert not missing["schema"] and "404" in missing["warnings"][0]
    r = client.post("/api/v1/ingestion-jobs", headers=engineer, json={"source_id": src["id"], "source_object_id": missing["id"]})
    assert r.status_code == 422 and "no discovered schema" in r.json()["error"]["message"]
    tickets = obj_named(objs, "/api/tickets")
    cols = {c["name"]: c["type"] for c in tickets["schema"]}
    assert cols["updated_at"] == "timestamp" and "requester_email" in cols and tickets["inferred_primary_key"] == ["ticket_id"]

    res = job(client, engineer, src, tickets)
    assert res["job"]["destination_name"] == "support_desk_tickets"
    run = run_of(client, engineer, res)
    assert run["records_out"] == len(demo_api.TICKETS) == 1200  # 12 pages of 100
    assert bronze(client, engineer, "support_desk_tickets")["row_count"] == 1200


def test_rest_cursor_pagination_and_nested_objects(client, engineer, rest_base):
    src, objs = connect(client, engineer, "Support events", "rest_api",
                        rest_config(rest_base, pagination="cursor", cursor_param="cursor", next_cursor_path="next_cursor"))
    run = run_of(client, engineer, job(client, engineer, src, obj_named(objs, "/api/events"), destination_name="support_events"))
    assert run["records_out"] == 450

    agents = obj_named(objs, "/api/agents")
    assert {"team_name", "team_region", "skills"} <= {c["name"] for c in agents["schema"]}
    run_of(client, engineer, job(client, engineer, src, agents, destination_name="support_agents"))
    row = preview_rows(client, engineer, bronze(client, engineer, "support_agents")["id"])[0]
    assert row["team_region"] and row["skills"].startswith("[")  # lists kept as JSON text


def test_rest_next_page_url_must_stay_on_same_host(rest_base):
    c = RestApiConnector(rest_config(rest_base), {"credential": TOKEN})
    assert c._same_origin("/api/tickets?page=2").startswith(rest_base)
    with pytest.raises(ConnectorError, match="another host"):
        c._same_origin("http://evil.example/api/tickets?page=2")


def test_rest_incremental_watermark(client, engineer, rest_base):
    src, objs = connect(client, engineer, "Support incremental", "rest_api",
                        rest_config(rest_base, incremental_param="updated_since"))
    res = job(client, engineer, src, obj_named(objs, "/api/tickets"), mode="incremental", watermark_column="updated_at",
              destination_name="tickets_incremental")
    first = run_of(client, engineer, res)
    assert first["records_out"] == 1200 and first["watermark_to"]

    later = (dt.datetime.now() + dt.timedelta(days=1)).replace(microsecond=0)
    new = [{**demo_api.TICKETS[0], "ticket_id": 5000 + i, "updated_at": (later + dt.timedelta(minutes=i)).isoformat()} for i in range(2)]
    demo_api.TICKETS.extend(new)
    second = rerun(client, engineer, res["job"]["id"])
    assert second["records_out"] == 2
    assert second["watermark_from"] == first["watermark_to"] and second["watermark_to"] == new[1]["updated_at"]
    assert bronze(client, engineer, "tickets_incremental")["row_count"] == 1202

    third = rerun(client, engineer, res["job"]["id"])
    assert third["records_out"] == 0 and any("No new rows" in line["msg"] for line in third["logs"])


def test_incremental_job_can_repeat_on_schedule(client, engineer, rest_base, db):
    from app.models import IngestionJob, IngestionRun
    from app.services.scheduler import tick

    src, objs = connect(client, engineer, "Support scheduled", "rest_api", rest_config(rest_base))
    res = job(client, engineer, src, obj_named(objs, "/api/tickets"), mode="incremental", watermark_column="updated_at",
              destination_name="tickets_every_15", schedule_interval_minutes=15, run_now=False)
    assert res["run"] is None and res["job"]["next_run_at"]
    j = db.get(IngestionJob, res["job"]["id"])
    j.next_run_at = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    db.commit()
    assert tick()["started"] >= 1
    db.expire_all()
    runs = db.query(IngestionRun).filter(IngestionRun.job_id == j.id).all()
    assert len(runs) == 1 and runs[0].status == "succeeded"
    assert runs[0].trigger == "schedule"
    assert db.get(IngestionJob, j.id).next_run_at.replace(tzinfo=dt.UTC) > dt.datetime.now(dt.UTC)
    assert tick()["started"] == 0  # not due again before 15 minutes

    # a full-load job never keeps a schedule interval
    full = job(client, engineer, src, obj_named(objs, "/api/agents"), destination_name="agents_full",
               schedule_interval_minutes=15, run_now=False)
    assert full["job"]["schedule_interval_minutes"] is None and full["job"]["next_run_at"] is None


# ── PostgreSQL ────────────────────────────────────────────────────────────
def pg_source_config(cfg, **over):
    return {"host": cfg["host"], "port": cfg["port"], "database": cfg["database"], "username": cfg["username"],
            "password": cfg["password"], **over}


def test_postgres_discovery_uses_catalogue_types_and_keys(client, engineer, pg_config):
    src, objs = connect(client, engineer, "Shop PG", "postgres", pg_source_config(pg_config))
    assert {"public.customers", "public.orders", "public.products"} <= {o["name"] for o in objs}
    orders = obj_named(objs, "public.orders")
    cols = {c["name"]: c for c in orders["schema"]}
    assert orders["inferred_primary_key"] == ["order_id"] and orders["object_type"] == "table"
    assert cols["amount"]["type"] == "double" and cols["amount"]["source_type"] == "numeric"
    assert cols["order_date"]["type"] == "date" and cols["updated_at"]["type"] == "timestamp"
    assert cols["order_id"]["nullable"] is False and cols["order_id"]["primary_key"] is True

    with pg_admin(pg_config) as conn:
        expected = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    assert orders["row_estimate"] == expected
    res = job(client, engineer, src, orders)
    assert res["job"]["destination_name"] == "shop_pg_orders"
    run = run_of(client, engineer, res)
    assert run["records_out"] == expected
    assert bronze(client, engineer, "shop_pg_orders")["row_count"] == expected


def test_postgres_incremental_watermark(client, engineer, pg_config):
    table = f"orbit_it_{uuid.uuid4().hex[:8]}"
    base = dt.datetime(2026, 1, 1, 12, 0)
    with pg_admin(pg_config) as conn:
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, label TEXT, amount NUMERIC(10,2), updated_at TIMESTAMP NOT NULL)")
        conn.execute(f"INSERT INTO {table} VALUES (1,'a',10.50,%s),(2,'b',20.00,%s),(3,'c',30.25,%s)",
                     (base, base + dt.timedelta(hours=1), base + dt.timedelta(hours=2)))
    try:
        src, objs = connect(client, engineer, f"PG inc {table}", "postgres", pg_source_config(pg_config, table_filter=table))
        assert [o["name"] for o in objs] == [f"public.{table}"]
        res = job(client, engineer, src, objs[0], mode="incremental", watermark_column="updated_at", destination_name=table)
        first = run_of(client, engineer, res)
        assert first["records_out"] == 3 and first["watermark_to"] == "2026-01-01T14:00:00"

        with pg_admin(pg_config) as conn:
            conn.execute(f"INSERT INTO {table} VALUES (4,'d',1,%s),(5,'e',2,%s),(6,'late',3,%s)",
                         (base + dt.timedelta(hours=3), base + dt.timedelta(hours=4), base))  # id 6 is older than the watermark
        second = rerun(client, engineer, res["job"]["id"])
        assert second["records_out"] == 2 and second["watermark_to"] == "2026-01-01T16:00:00"
        ds = bronze(client, engineer, table)
        assert ds["row_count"] == 5
        rows = preview_rows(client, engineer, ds["id"])
        assert sorted(r["id"] for r in rows) == [1, 2, 3, 4, 5]
    finally:
        with pg_admin(pg_config) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {table}")


def test_postgres_bad_credentials_cannot_activate(client, engineer, pg_config):
    r = client.post("/api/v1/sources", headers=engineer, json={"name": "PG wrong pw", "connector_type": "postgres",
                                                               "config": pg_source_config(pg_config, password="Wr0ng-Passw0rd")})
    sid = r.json()["id"]
    t = client.post(f"/api/v1/sources/{sid}/test", headers=engineer).json()
    assert not t["ok"] and "Authentication failed" in t["message"]
    assert client.post(f"/api/v1/sources/{sid}/activate", headers=engineer).status_code == 422
    assert "Wr0ng-Passw0rd" not in str(client.get(f"/api/v1/sources/{sid}", headers=engineer).json())


def test_postgres_session_is_read_only_and_names_are_checked(pg_config):
    c = PostgresConnector(pg_source_config(pg_config), {"password": pg_config["password"]})
    with pytest.raises(DataError, match="not found"):
        c.read("public.orders; DROP TABLE orders")
    with pytest.raises(ConnectorError, match="read-only"):
        with c._session() as conn:
            conn.execute("CREATE TABLE orbit_should_fail (x int)")


# ── MySQL ─────────────────────────────────────────────────────────────────
def test_mysql_discover_and_incremental(client, engineer, mysql_config):
    src, objs = connect(client, engineer, "Inventory MySQL", "mysql", {**mysql_config})
    assert {"warehouses", "stock_levels"} <= {o["name"] for o in objs}
    stock = obj_named(objs, "stock_levels")
    cols = {c["name"]: c["type"] for c in stock["schema"]}
    assert stock["inferred_primary_key"] == ["id"] and cols["updated_at"] == "timestamp" and cols["quantity"] == "integer"

    res = job(client, engineer, src, stock, mode="incremental", watermark_column="updated_at")
    assert res["job"]["destination_name"] == "inventory_mysql_stock_levels"
    first = run_of(client, engineer, res)
    assert first["records_out"] == stock["row_estimate"] and first["watermark_to"]
    assert rerun(client, engineer, res["job"]["id"])["records_out"] == 0
