"""Week 6 rules: analysts read Silver and Gold (R4), stale data is flagged (R5), the star schema reaches SQL Studio and the AI."""
import json

import pytest

from app.core.config import get_settings
from app.services import llm
from tests.conftest import bronze, cleaned, run_pipeline
from tests.test_medallion import customers, facts, star
from tests.test_pipeline_tools import chain, node, rows
from tests.test_warehouse import demo, shop


def fake_ai(monkeypatch, sql, seen=None):
    replies = [{"answerable": True, "sql": sql}]

    def chat(system, user):
        if seen is not None:
            seen.append(user)
        if replies:
            return replies.pop(0), {"model": "fake", "ms": 1}
        data = json.loads(user.split('">', 1)[1].split("</result>")[0])
        return {"answer": f"The total is {data[0]['revenue']}.", "key_findings": [], "caveats": [], "follow_ups": []}, {"model": "fake", "ms": 1}

    monkeypatch.setattr(llm, "status", lambda: {"reachable": True, "model_available": True, "model": "fake", "url": "x", "error": None})
    monkeypatch.setattr(llm, "chat_json", chat)


# ── R4 ───────────────────────────────────────────────────────────────────
def test_r4_catalogue(client, analyst, engineer, as_admin, sales):
    b = sales["bronze"]
    names = {d["qualified_name"] for d in client.get("/api/v1/datasets", headers=analyst).json()}
    assert b["qualified_name"] not in names and {sales["silver"]["qualified_name"], sales["gold"]["qualified_name"]} <= names
    for path in ("", "/preview", "/profile", "/lineage"):
        assert client.get(f"/api/v1/datasets/{b['id']}{path}", headers=analyst).status_code == 404
    assert client.get(f"/api/v1/datasets/{b['id']}", headers=engineer).status_code == 200
    assert client.get(f"/api/v1/datasets/{b['id']}", headers=as_admin).status_code == 200
    assert client.get("/api/v1/datasets/search/all?q=sales", headers=analyst).json()["datasets"][0]["id"] != b["id"]
    lineage = client.get(f"/api/v1/datasets/{sales['silver']['id']}/lineage", headers=analyst).json()
    assert lineage["sources"] == []  # the Bronze source is not revealed


def test_r4_sql_studio(client, analyst, engineer, sales):
    q = f"SELECT count(*) FROM {sales['bronze']['qualified_name']}"
    assert client.post("/api/v1/sql/execute", headers=analyst, json={"sql": q}).status_code in (403, 404, 422)
    assert sales["bronze"]["qualified_name"] not in {t["qualified_name"] for t in client.get("/api/v1/sql/schema", headers=analyst).json()}
    assert client.post("/api/v1/sql/execute", headers=engineer, json={"sql": q}).status_code == 200


def test_r4_ai_analyst(client, analyst, sales, monkeypatch):
    seen = []
    fake_ai(monkeypatch, f"SELECT round(sum(revenue), 2) AS revenue FROM {sales['gold']['qualified_name']}", seen)
    client.post("/api/v1/ai/ask", headers=analyst, json={"question": "What are the total sales?"})
    assert seen and "bronze.sales" not in seen[0] and sales["gold"]["qualified_name"] in seen[0]


def test_r4_machine_learning(client, analyst, sales):
    ids = {d["id"] for d in client.get("/api/v1/ml/datasets", headers=analyst).json()}
    assert sales["bronze"]["id"] not in ids and sales["silver"]["id"] in ids
    r = client.post("/api/v1/ml/experiments", headers=analyst, json={"dataset_id": sales["bronze"]["id"], "task": "regression", "model_type": "ridge_regression",
                                                                     "target": "amount", "features": ["quantity"]})
    assert r.status_code in (403, 404, 422)


def test_r4_dashboards(client, analyst, engineer, sales):
    d = client.post("/api/v1/dashboards", headers=engineer, json={"title": "Raw", "widgets": [
        {"title": "Rows", "type": "kpi", "source": {"sql": f"SELECT count(*) AS n FROM {sales['bronze']['qualified_name']}"}}]}).json()
    widget = d["widgets"][0]["id"]
    assert client.post(f"/api/v1/dashboards/{d['id']}/data", headers=engineer, json={}).json()["widgets"][widget]["error"] is None
    assert client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={}).json()["widgets"][widget]["error"]


def test_r4_exception_with_allowed_roles(client, analyst, engineer, sales):
    b = sales["bronze"]
    client.patch(f"/api/v1/datasets/{b['id']}", headers=engineer, json={"allowed_roles": ["analyst", "data_engineer"]})
    assert client.get(f"/api/v1/datasets/{b['id']}/preview", headers=analyst).status_code == 200
    assert client.post("/api/v1/sql/execute", headers=analyst, json={"sql": f"SELECT count(*) FROM {b['qualified_name']}"}).status_code == 200
    client.patch(f"/api/v1/datasets/{b['id']}", headers=engineer, json={"allowed_roles": []})
    assert client.get(f"/api/v1/datasets/{b['id']}/preview", headers=analyst).status_code == 404


# ── R5 ───────────────────────────────────────────────────────────────────
def test_r5_freshness_warning(client, analyst, sales, monkeypatch):
    g = sales["gold"]["qualified_name"]
    sql = f"SELECT sum(revenue) AS revenue FROM {g}"
    d = client.post("/api/v1/dashboards", headers=analyst, json={"title": "Fresh", "widgets": [{"title": "Total", "type": "kpi", "source": {"sql": sql}}]}).json()
    assert client.post("/api/v1/sql/execute", headers=analyst, json={"sql": sql}).json()["stale"] == []
    assert client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={}).json()["stale"] == []
    monkeypatch.setattr(get_settings(), "stale_after_hours", -1)
    stale = client.post("/api/v1/sql/execute", headers=analyst, json={"sql": sql}).json()["stale"]
    assert [s["dataset"] for s in stale] == [g] and stale[0]["limit_hours"] == -1
    data = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={}).json()
    assert [s["dataset"] for s in data["stale"]] == [g] and data["widgets"][d["widgets"][0]["id"]]["stale"][0]["dataset"] == g


# ── duplicates ───────────────────────────────────────────────────────────
def test_a_duplicate_counts_once_everywhere(client, engineer, analyst, monkeypatch):
    b = bronze(client, engineer, "dup_orders", "order_id,amount\n1,10\n2,20\n2,20\n3,30\n")
    assert b["row_count"] == 4
    run_pipeline(client, engineer, "dup silver", cleaned(chain(node("in", "dataset_input", dataset_id=b["id"]), node("o", "output", layer="silver", name="dup_clean")), ["order_id"]))
    s, ds = rows(client, engineer, "silver", "dup_clean")
    assert len(s) == 3
    run_pipeline(client, engineer, "dup gold", chain(node("in", "dataset_input", dataset_id=ds["id"]),
                                                     node("a", "aggregate", aggregations=[{"func": "sum", "column": "amount", "alias": "revenue"}, {"func": "count", "alias": "orders"}]),
                                                     node("o", "output", layer="gold", name="dup_kpi")))
    assert rows(client, engineer, "gold", "dup_kpi")[0] == [{"revenue": 60, "orders": 3}]
    d = client.post("/api/v1/dashboards", headers=analyst, json={"title": "Dup", "widgets": [{"title": "Revenue", "type": "kpi", "source": {"sql": "SELECT revenue, orders FROM gold.dup_kpi"}}]}).json()
    w = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={}).json()["widgets"][d["widgets"][0]["id"]]
    assert w["rows"] == [[60, 3]]
    fake_ai(monkeypatch, "SELECT revenue FROM gold.dup_kpi")
    msg = client.post("/api/v1/ai/ask", headers=analyst, json={"question": "What is the revenue?"}).json()["message"]
    assert "The total is 60" in json.dumps(msg)


# ── star schema for analysts ─────────────────────────────────────────────
def test_sql_studio_knows_the_star_schema(client, engineer, analyst):
    run_pipeline(client, engineer, "star sql", star(customers(client, engineer), facts(client, engineer)))
    tree = {t["name"]: t for t in client.get("/api/v1/sql/schema", headers=analyst).json()}
    assert tree["fact_sales"]["model_role"] == "fact" and tree["dim_customer"]["model_role"] == "dimension"
    join = tree["fact_sales"]["joins"][0]
    assert join["dimension"] == "gold.dim_customer" and join["key"] == "customer_key"
    r = client.post("/api/v1/sql/execute", headers=analyst, json={"sql": f"SELECT dim_customer.name, sum(fact_sales.amount) AS total FROM gold.fact_sales {join['sql']} GROUP BY 1"})
    assert r.status_code == 200, r.text
    assert {x[0]: x[1] for x in r.json()["rows"]} == {"Ana": 5, "Ben": 7, "Unknown": 13}


def test_ai_receives_the_relationships(client, engineer, analyst, monkeypatch):
    run_pipeline(client, engineer, "star ai", star(customers(client, engineer), facts(client, engineer)))
    seen = []
    fake_ai(monkeypatch, "SELECT sum(amount) AS revenue FROM gold.fact_sales", seen)
    client.post("/api/v1/ai/ask", headers=analyst, json={"question": "What are the sales of fact_sales by customer?"})
    assert "gold.dim_customer" in seen[0] and "JOIN gold.dim_customer ON fact_sales.customer_key = dim_customer.customer_key" in seen[0]


def test_demo_dashboard_reads_the_star_schema(client, engineer, analyst):
    run_pipeline(client, engineer, "shop star", shop(client, engineer, publish=False))
    d = demo.dashboard(client, engineer)
    data = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={}).json()
    assert all(w["error"] is None for w in data["widgets"].values()), data
    by = {w["title"]: data["widgets"][w["id"]] for w in d["widgets"]}
    assert by["Total revenue"]["rows"] == [[pytest.approx(351.5)]] and by["Orders"]["rows"] == [[3]]
    assert sum(r[1] for r in by["Revenue by region"]["rows"]) == pytest.approx(351.5)
