"""Week 6 — SQL Studio: read-only guard, sandboxed execution, limits, cancellation, history, saved queries, CSV export."""
import csv
import io
import threading
import time

import pytest

from app.core.config import get_settings
from app.services import sql_engine
from app.services.sql_engine import Plan, SqlError


def run(client, h, sql, **kw):
    return client.post("/api/v1/sql/execute", headers=h, json={"sql": sql, **kw})


def test_guard_refuses_everything_but_reading_datasets(client, analyst, sales):
    b = sales["silver"]["qualified_name"]
    refused = {
        f"INSERT INTO {b} VALUES (1)": "only SELECT",
        f"DROP TABLE {b}": "only SELECT",
        f"SELECT 1; DROP TABLE {b}": "one statement",
        "SELECT * FROM read_csv('/etc/passwd')": "not allowed",
        "SELECT * FROM 'data/runtime/x.parquet'": "",
        "SELECT getenv('ORBIT_JWT_SECRET')": "not allowed",
        "SELECT * FROM duckdb_settings()": "not allowed",
        "COPY (SELECT 1) TO 'x.csv'": "only SELECT",
        "ATTACH 'x.db'": "only SELECT",
        "PRAGMA database_list": "only SELECT",
        "SET enable_external_access = true": "only SELECT",
        "SELECT * FROM sales": "Qualify",
        "SELECT * FROM gold.does_not_exist": "does not exist or your role cannot read it",
        "SELECT * FROM main.bronze.sales": "layer.dataset",
        "SELEC 1": "",
    }
    for sql, msg in refused.items():
        r = client.post("/api/v1/sql/validate", headers=analyst, json={"sql": sql})
        assert r.status_code == 422, (sql, r.text)
        assert msg in r.json()["error"]["message"], (sql, r.json()["error"]["message"])
    ok = client.post("/api/v1/sql/validate", headers=analyst, json={"sql": f"WITH x AS (SELECT * FROM {b}) SELECT count(*) FROM x;"})
    assert ok.status_code == 200 and ok.json()["datasets"] == [b]


def test_runtime_sandbox_blocks_files_even_if_the_guard_is_bypassed(db):
    # Defence in depth: hand the engine a statement the guard would refuse.
    with pytest.raises(SqlError, match="disabled|Permission"):
        sql_engine.execute(db, Plan(sql="SELECT * FROM read_csv('/etc/hosts')", datasets=[], statement_type="SELECT"))


def test_results_match_an_independent_computation(client, analyst, sales):
    from tests.conftest import sales_csv

    b, g = sales["silver"]["qualified_name"], sales["gold"]["qualified_name"]
    r = run(client, analyst, f"SELECT region, count(*) AS n, round(sum(amount), 2) AS revenue FROM {b} GROUP BY region ORDER BY region")
    assert r.status_code == 200, r.text
    body = r.json()
    rows = list(csv.DictReader(io.StringIO(sales_csv())))
    expected = sorted((reg, sum(1 for x in rows if x["region"] == reg), round(sum(float(x["amount"]) for x in rows if x["region"] == reg), 2))
                      for reg in {x["region"] for x in rows})
    assert [(x[0], x[1], pytest.approx(x[2], abs=0.02)) for x in body["rows"]] == expected
    assert [c["name"] for c in body["columns"]] == ["region", "n", "revenue"]
    assert [c["type"] for c in body["columns"]] == ["string", "integer", "double"]
    assert body["datasets"] == [b] and not body["truncated"] and body["query_id"]

    # two layers in one query (join through a CTE); dates come back as ISO strings
    r = run(client, analyst, f"""WITH g AS (SELECT region, sum(revenue) AS total FROM {g} GROUP BY region)
        SELECT s.region, max(s.order_date) AS last_order, any_value(g.total) AS total
        FROM {b} s JOIN g USING (region) GROUP BY s.region ORDER BY total DESC""")
    assert r.status_code == 200, r.text
    out = r.json()["rows"]
    assert len(out) == 4 and out[0][1].count("-") == 2 and out[0][2] >= out[-1][2]
    assert set(r.json()["datasets"]) == {g, b}


def test_engine_errors_and_row_limit(client, analyst, sales, monkeypatch):
    b = sales["silver"]["qualified_name"]
    r = run(client, analyst, f"SELECT no_such_column FROM {b}")
    assert r.status_code == 422 and r.json()["error"]["code"] == "sql_error" and "no_such_column" in r.json()["error"]["message"]
    monkeypatch.setattr(get_settings(), "sql_max_rows", 100)
    r = run(client, analyst, f"SELECT * FROM {b}")
    assert r.status_code == 200 and r.json()["row_count"] == 100 and r.json()["truncated"] is True
    r = run(client, analyst, f"SELECT * FROM {b} LIMIT 100")
    assert r.json()["row_count"] == 100 and r.json()["truncated"] is False  # exactly at the limit is not truncated


def test_timeout_and_cancel(client, analyst, sales, monkeypatch):
    b = sales["silver"]["qualified_name"]
    slow = f"SELECT count(*) FROM {b} a, {b} b, {b} c, {b} d WHERE a.amount + b.amount + c.amount + d.amount > -1"
    monkeypatch.setattr(get_settings(), "sql_timeout_s", 1)
    t0 = time.time()
    r = run(client, analyst, slow)
    assert r.status_code == 408 and "time limit" in r.json()["error"]["message"]
    assert time.time() - t0 < 15

    monkeypatch.setattr(get_settings(), "sql_timeout_s", 60)
    out = {}
    th = threading.Thread(target=lambda: out.setdefault("r", run(client, analyst, slow, run_id="cancel-test-0001")))
    th.start()
    cancelled = False
    for _ in range(100):
        time.sleep(0.1)
        if client.post("/api/v1/sql/runs/cancel-test-0001/cancel", headers=analyst).json()["cancelled"]:
            cancelled = True
            break
    th.join(30)
    assert cancelled and out["r"].status_code == 409 and out["r"].json()["error"]["code"] == "sql_cancelled"
    assert client.post("/api/v1/sql/runs/cancel-test-0001/cancel", headers=analyst).json()["cancelled"] is False

    statuses = [h["status"] for h in client.get("/api/v1/sql/history?limit=10", headers=analyst).json()["items"]]
    assert "cancelled" in statuses and "failed" in statuses


def test_dataset_access_rights_apply_everywhere(client, as_admin, analyst, engineer, sales):
    g = sales["gold"]
    # only data engineers / admins manage access rights
    assert client.patch(f"/api/v1/datasets/{g['id']}", headers=analyst, json={"allowed_roles": ["analyst"]}).status_code == 403
    r = client.patch(f"/api/v1/datasets/{g['id']}", headers=engineer, json={"allowed_roles": ["data_engineer"]})
    assert r.status_code == 200 and r.json()["allowed_roles"] == ["data_engineer"]

    r = run(client, analyst, f"SELECT * FROM {g['qualified_name']}")
    assert r.status_code == 422 and "cannot read" in r.json()["error"]["message"]
    assert client.get(f"/api/v1/datasets/{g['id']}", headers=analyst).status_code == 404
    assert all(d["id"] != g["id"] for d in client.get("/api/v1/datasets", headers=analyst).json())
    assert all(d["qualified_name"] != g["qualified_name"] for d in client.get("/api/v1/sql/schema", headers=analyst).json())
    assert run(client, as_admin, f"SELECT count(*) FROM {g['qualified_name']}").status_code == 200  # admins always read
    assert run(client, engineer, f"SELECT count(*) FROM {g['qualified_name']}").status_code == 200

    client.patch(f"/api/v1/datasets/{g['id']}", headers=engineer, json={"allowed_roles": []})
    assert run(client, analyst, f"SELECT count(*) FROM {g['qualified_name']}").status_code == 200


def test_history_is_private_and_records_failures(client, analyst, engineer, sales):
    marker = "history_marker_42"
    run(client, engineer, f"SELECT 1 AS {marker}")
    run(client, analyst, f"SELECT broken FROM {sales['silver']['qualified_name']} -- {marker}")
    mine = client.get(f"/api/v1/sql/history?q={marker}", headers=analyst).json()["items"]
    assert len(mine) == 1 and mine[0]["status"] == "failed" and "broken" in mine[0]["error"]
    theirs = client.get(f"/api/v1/sql/history?q={marker}", headers=engineer).json()["items"]
    assert len(theirs) == 1 and theirs[0]["status"] == "succeeded" and theirs[0]["row_count"] == 1


def test_saved_queries(client, analyst, engineer, as_admin, sales):
    sql = f"SELECT region, sum(revenue) AS revenue FROM {sales['gold']['qualified_name']} GROUP BY region"
    r = client.post("/api/v1/sql/saved", headers=analyst, json={"title": "Revenue by region", "sql": sql + ";"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["sql"] == sql and r.json()["datasets"] == [sales["gold"]["qualified_name"]]
    assert client.post("/api/v1/sql/saved", headers=engineer, json={"title": "revenue BY region", "sql": sql}).status_code == 409
    assert client.post("/api/v1/sql/saved", headers=analyst, json={"title": "Bad", "sql": "DELETE FROM gold.x"}).status_code == 422

    item = next(s for s in client.get("/api/v1/sql/saved", headers=engineer).json() if s["id"] == sid)  # shared
    assert item["owner"] and item["is_saved"]
    assert client.patch(f"/api/v1/sql/saved/{sid}", headers=engineer, json={"title": "Mine now"}).status_code == 403
    assert client.patch(f"/api/v1/sql/saved/{sid}", headers=analyst, json={"title": "Revenue per region"}).json()["title"] == "Revenue per region"
    assert client.delete(f"/api/v1/sql/saved/{sid}", headers=as_admin).status_code == 204
    assert all(s["id"] != sid for s in client.get("/api/v1/sql/saved", headers=analyst).json())


def test_csv_export_and_schema(client, analyst, as_admin, sales):
    b = sales["silver"]
    r = client.post("/api/v1/sql/export", headers=analyst, json={"sql": f"SELECT order_id, amount FROM {b['qualified_name']} ORDER BY order_id"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["order_id", "amount"] and len(rows) - 1 == b["row_count"] == int(r.headers["x-orbit-rows"])
    assert r.headers["x-orbit-truncated"] == "false"
    assert any(e["action"] == "sql.export" for e in client.get("/api/v1/audit?action=sql.export", headers=as_admin).json()["items"])
    tree = {d["qualified_name"]: d for d in client.get("/api/v1/sql/schema", headers=analyst).json()}
    assert list(tree)[0].startswith("gold.") and "amount" in {c["name"] for c in tree[b["qualified_name"]]["columns"]}


def test_browser_can_read_the_export_headers(client, analyst, sales):
    origin = get_settings().cors_origin_list[0]
    r = client.post("/api/v1/sql/export", headers={**analyst, "Origin": origin}, json={"sql": f"SELECT 1 FROM {sales['gold']['qualified_name']}"})
    exposed = {h.strip().lower() for h in r.headers["access-control-expose-headers"].split(",")}
    assert {"x-orbit-rows", "x-orbit-truncated"} <= exposed
