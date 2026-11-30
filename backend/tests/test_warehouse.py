"""Star schema of the shop (SCD2) and its copy in the PostgreSQL warehouse."""
import datetime as dt
import importlib.util
import uuid
from pathlib import Path

import psycopg
import pytest

from app.core.config import get_settings
from app.services import warehouse
from tests.conftest import bronze, cleaned, run_pipeline
from tests.test_pipeline_tools import chain, node, pipeline, rows, run, validate

SPEC = importlib.util.spec_from_file_location("demo_shop_star", Path(__file__).resolve().parents[2] / "samples" / "demo_shop_star.py")
demo = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(demo)


def silver(client, h, name, csv, key):
    b = bronze(client, h, f"{name}_raw", csv)
    run_pipeline(client, h, f"{name} {uuid.uuid4().hex[:5]}", cleaned(chain(node("in", "dataset_input", dataset_id=b["id"]), node("o", "output", layer="silver", name=name)), [key]))
    return next(d for d in client.get("/api/v1/datasets?layer=silver", headers=h).json() if d["name"] == name)


CUSTOMERS = "customer_id,company_name,email,segment,region,country,status\n1,Atlas,a@x.io,SMB,Europe,France,active\n2,Nova,n@x.io,SMB,APAC,Japan,active\n"
PRODUCTS = "product_id,name,category,unit_price\n7,Desk,Office,100.5\n"


def orders_csv():
    today = dt.date.today()
    return ("order_id,customer_id,product_id,order_date,quantity,amount,currency,status\n"
            f"100,1,7,{today - dt.timedelta(days=10)},1,100.5,USD,completed\n"
            f"101,1,7,{today + dt.timedelta(days=10)},2,201,USD,pending\n"
            f"102,99,8,{today - dt.timedelta(days=5)},1,50,USD,completed\n")


def shop(client, h, publish):
    return demo.shop_graph(silver(client, h, "customers_clean", CUSTOMERS, "customer_id"), silver(client, h, "products_clean", PRODUCTS, "product_id"),
                           silver(client, h, "orders_clean", orders_csv(), "order_id"), publish=publish)


def test_an_order_points_to_the_customer_version_valid_at_its_date(client, engineer):
    p = pipeline(client, engineer, shop(client, engineer, publish=False))
    run(client, engineer, p["id"])
    silver(client, engineer, "customers_clean", CUSTOMERS.replace("Atlas,a@x.io,SMB,Europe", "Atlas,a@x.io,SMB,LATAM"), "customer_id")
    run(client, engineer, p["id"])
    dim, ds = rows(client, engineer, "gold", "dim_customer")
    atlas = sorted((r for r in dim if r["customer_id"] == 1), key=lambda r: r["valid_from"])
    assert [r["region"] for r in atlas] == ["Europe", "LATAM"] and ds["primary_key"] == ["customer_key"]
    assert atlas[0]["valid_to"] is not None and atlas[1]["valid_to"] is None and atlas[0]["customer_key"] != atlas[1]["customer_key"]
    assert any(r["customer_key"] == -1 and r["company_name"] == "Unknown" for r in dim)
    fact, fs = rows(client, engineer, "gold", "fact_orders")
    by = {r["order_id"]: r for r in fact}
    assert by[100]["customer_key"] == atlas[0]["customer_key"]  # ordered before the change: first version
    assert by[101]["customer_key"] == atlas[1]["customer_key"]  # ordered after the change: new version
    assert by[102]["customer_key"] == -1 and by[102]["product_key"] == -1 and len(fact) == 3  # unknown customer and product, the sale is kept
    assert all(r["date_key"] > 20200000 for r in fact) and {r["relationships"] is None for r in [fs]} == {False}
    mart, ms = rows(client, engineer, "gold", "revenue_by_region_month")
    assert ms["model_role"] == "mart" and abs(sum(r["revenue"] for r in mart) - 351.5) < 0.01
    assert {r["region"] for r in mart} >= {"Europe", "LATAM", "Unknown"}


# ── warehouse (needs the warehouse-db container) ─────────────────────────
@pytest.fixture
def wh():
    url = get_settings().warehouse_url
    if not url:
        pytest.skip("ORBIT_WAREHOUSE_URL is not set")
    try:
        conn = psycopg.connect(url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"warehouse-db not reachable: {exc}")
    conn.execute("DROP SCHEMA IF EXISTS warehouse CASCADE")
    yield conn
    conn.execute("DROP SCHEMA IF EXISTS warehouse CASCADE")
    conn.close()


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM warehouse.{table}").fetchone()[0]


def test_constraints_and_totals(client, engineer, wh):
    p = pipeline(client, engineer, shop(client, engineer, publish=True))
    d = run(client, engineer, p["id"])
    art = d["artifacts"][0]
    assert art["status"] == "succeeded" and "totals match Gold" in art["message"]
    assert [t["table"] for t in art["details"]["tables"]][-2:] == ["warehouse.fact_orders", "warehouse.revenue_by_region_month"]
    assert count(wh, "fact_orders") == 3 and wh.execute("SELECT sum(amount) FROM warehouse.fact_orders").fetchone()[0] == pytest.approx(351.5)
    kinds = wh.execute("""SELECT contype, count(*) FROM pg_constraint c JOIN pg_class t ON c.conrelid = t.oid WHERE t.relname = 'fact_orders' GROUP BY 1""").fetchall()
    assert dict(kinds) == {"p": 1, "f": 4}
    assert {r[0] for r in wh.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'warehouse' AND tablename = 'fact_orders'")} >= {
        "ix_fact_orders_customer_key", "ix_fact_orders_product_key", "ix_fact_orders_date_key", "ix_fact_orders_status_key"}
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        wh.execute("UPDATE warehouse.fact_orders SET customer_key = 123456 WHERE order_id = 100")
    pubs = client.get("/api/v1/warehouse/publications", headers=engineer).json()
    assert pubs[0]["status"] == "succeeded" and pubs[0]["run_id"] == d["id"] and len(pubs[0]["tables"]) == 6


def test_replay_creates_no_duplicates(client, engineer, wh):
    p = pipeline(client, engineer, shop(client, engineer, publish=True))
    run(client, engineer, p["id"])
    first = count(wh, "fact_orders"), count(wh, "dim_product")
    run(client, engineer, p["id"])
    assert (count(wh, "fact_orders"), count(wh, "dim_product")) == first and len(client.get("/api/v1/warehouse/publications", headers=engineer).json()) == 2


def test_error_cancels_the_whole_publication(client, engineer, wh, monkeypatch):
    p = pipeline(client, engineer, shop(client, engineer, publish=True))
    run(client, engineer, p["id"])
    before = wh.execute("SELECT count(*), sum(amount) FROM warehouse.fact_orders").fetchone()
    silver(client, engineer, "orders_clean", orders_csv() + f"103,2,7,{dt.date.today()},1,9,USD,completed\n", "order_id")
    original = warehouse._load

    def broken(cur, ds, table):
        if ds.name == "fact_orders":
            raise RuntimeError("disk full")
        original(cur, ds, table)

    monkeypatch.setattr(warehouse, "_load", broken)
    d = run(client, engineer, p["id"], ok=False)
    assert d["status"] == "failed" and "disk full" in d["error_message"]
    assert wh.execute("SELECT count(*), sum(amount) FROM warehouse.fact_orders").fetchone() == before
    pubs = client.get("/api/v1/warehouse/publications", headers=engineer).json()
    assert pubs[0]["status"] == "failed" and "disk full" in pubs[0]["error_message"]


def test_a_difference_with_gold_fails_the_run(client, engineer, wh, monkeypatch):
    p = pipeline(client, engineer, shop(client, engineer, publish=True))
    real = warehouse._warehouse_stats
    monkeypatch.setattr(warehouse, "_warehouse_stats", lambda cur, name, has: {**real(cur, name, has), "rows": real(cur, name, has)["rows"] + (name == "fact_orders")})
    d = run(client, engineer, p["id"], ok=False)
    assert d["status"] == "failed" and "does not match Gold" in d["error_message"] and "3 rows in Gold, 4 in the warehouse" in d["error_message"]
    assert wh.execute("SELECT to_regclass('warehouse.fact_orders')").fetchone()[0] is None  # nothing was kept


def test_publication_needs_model_outputs(client, engineer):
    s = silver(client, engineer, "plain", "id,v\n1,2\n", "id")
    g = {"nodes": [node("i", "dataset_input", dataset_id=s["id"]), node("o", "output", layer="gold", name="plain_gold"), node("w", "warehouse_publish")],
         "edges": [{"source": "i", "target": "o"}, {"source": "o", "target": "w"}]}
    assert any("role in the data model" in i["message"] for i in validate(client, engineer, g)["issues"])
    full = shop(client, engineer, publish=True)
    full["edges"] = [e for e in full["edges"] if not (e["source"] == "dim_status" and e["target"] == "warehouse")]
    assert any("gold.dim_status" in i["message"] for i in validate(client, engineer, full)["issues"])
