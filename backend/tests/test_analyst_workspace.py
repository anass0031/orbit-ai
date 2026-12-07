"""Analyst features — dashboards, SQL Studio upgrades, dataset exploration & documentation, glossary, favourites."""
import pytest

from app.services import llm
from tests.conftest import bronze


# ── dashboards ───────────────────────────────────────────────────────────
def test_dashboard_widgets_filters_and_rights(client, analyst, engineer, as_admin, sales):
    g = sales["gold"]["qualified_name"]
    saved = client.post("/api/v1/sql/saved", headers=analyst, json={
        "title": "Revenue of a region", "sql": f"SELECT month, revenue FROM {g} WHERE region = {{{{region}}}} ORDER BY month"}).json()
    assert saved["params"] == ["region"]
    body = {"title": "Sales overview", "filters": [{"name": "region", "type": "string", "default": "Europe", "label": "Region"}],
            "refresh_minutes": 5, "widgets": [
                {"title": "Total revenue", "type": "kpi", "source": {"sql": f"SELECT round(sum(revenue), 2) AS revenue FROM {g}"}, "width": 3},
                {"title": "Region trend", "type": "line", "source": {"saved_query_id": saved["id"]}, "x": "month", "y": ["revenue"]},
                {"title": "By region", "type": "pie", "source": {"sql": f"SELECT region, sum(revenue) AS revenue FROM {g} GROUP BY 1"},
                 "x": "region", "y": ["revenue"]}]}
    assert client.post("/api/v1/dashboards", headers=analyst, json={**body, "widgets": [{"type": "radar", "source": {"sql": "SELECT 1"}}]}).status_code == 422
    bad = client.post("/api/v1/dashboards", headers=analyst, json={**body, "filters": [], "title": "x"})
    assert bad.status_code == 422 and "is not a dashboard filter" in bad.json()["error"]["message"]
    r = client.post("/api/v1/dashboards", headers=analyst, json=body)
    assert r.status_code == 201, r.text
    d = r.json()
    data = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={"values": {}}).json()
    w = {x["title"]: data["widgets"][x["id"]] for x in d["widgets"]}
    total = w["Total revenue"]["rows"][0][0]
    assert abs(total - sum(r[1] for r in w["By region"]["rows"])) < 0.05 and len(w["By region"]["rows"]) == 4
    eu = w["Region trend"]["rows"]
    apac = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={"values": {"region": "APAC"}}).json()
    assert data["values"]["region"] == "Europe" and apac["widgets"][d["widgets"][1]["id"]]["rows"] != eu
    inj = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={"values": {"region": "x' OR '1'='1"}}).json()
    assert inj["widgets"][d["widgets"][1]["id"]]["rows"] == []  # filter values are literals, never SQL

    # shared: the engineer sees it but cannot change it; the viewer's dataset rights apply to each widget
    assert any(x["id"] == d["id"] for x in client.get("/api/v1/dashboards", headers=engineer).json())
    assert client.put(f"/api/v1/dashboards/{d['id']}", headers=engineer, json={"title": "mine"}).status_code == 403
    client.patch(f"/api/v1/datasets/{sales['gold']['id']}", headers=engineer, json={"allowed_roles": ["data_engineer"]})
    hidden = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={"values": {}}).json()
    assert all("cannot read" in x["error"] for x in hidden["widgets"].values())
    client.patch(f"/api/v1/datasets/{sales['gold']['id']}", headers=engineer, json={"allowed_roles": []})

    one = client.post(f"/api/v1/dashboards/{d['id']}/widgets", headers=analyst, json={
        "title": "Rows", "type": "table", "source": {"sql": f"SELECT count(*) AS n FROM {sales['silver']['qualified_name']}"}}).json()
    assert len(one["widgets"]) == 4
    copy = client.post(f"/api/v1/dashboards/{d['id']}/duplicate", headers=engineer).json()
    assert copy["title"] == "Sales overview (copy)" and not copy["shared"] and len(copy["widgets"]) == 4
    client.put(f"/api/v1/dashboards/{d['id']}", headers=analyst, json={"shared": False})
    assert client.get(f"/api/v1/dashboards/{d['id']}", headers=engineer).status_code == 404
    assert client.get(f"/api/v1/dashboards/{d['id']}", headers=as_admin).status_code == 200
    assert client.delete(f"/api/v1/dashboards/{d['id']}", headers=analyst).status_code == 204


# ── SQL Studio upgrades ──────────────────────────────────────────────────
def test_sql_parameters_format_and_export(client, analyst, sales):
    g = sales["gold"]["qualified_name"]
    sql = f"select region, sum(revenue) as revenue from {g} where month >= {{{{since}}}} and orders > {{{{min_orders}}}} group by 1"
    v = client.post("/api/v1/sql/validate", headers=analyst, json={"sql": sql}).json()
    assert v["valid"] and v["params"] == ["min_orders", "since"]
    missing = client.post("/api/v1/sql/execute", headers=analyst, json={"sql": sql})
    assert missing.status_code == 422 and missing.json()["error"]["message"] == "Give a value for {{min_orders}}, {{since}}"
    months = sorted({str(r[0]) for r in client.post("/api/v1/sql/execute", headers=analyst, json={"sql": f"SELECT DISTINCT month FROM {g}"}).json()["rows"]})
    r = client.post("/api/v1/sql/execute", headers=analyst, json={"sql": sql, "params": {"since": months[-2][:10], "min_orders": 0}})
    assert r.status_code == 200 and r.json()["row_count"] == 4
    hist = client.get("/api/v1/sql/history?limit=1", headers=analyst).json()["items"][0]
    assert f"DATE '{months[-2][:10]}'" in hist["sql"] and "{{" not in hist["sql"]  # the history keeps what really ran
    exp = client.post("/api/v1/sql/export", headers=analyst, json={"sql": sql, "params": {"since": months[0][:10], "min_orders": 0}})
    assert exp.status_code == 200 and exp.headers["x-orbit-rows"] == "4"
    f = client.post("/api/v1/sql/format", headers=analyst, json={"sql": sql}).json()["sql"]
    assert f.startswith("SELECT") and "\n" in f and "{{since}}" in f and "{{min_orders}}" in f


def test_sql_ai_assist(client, analyst, sales, monkeypatch):
    g = sales["gold"]["qualified_name"]
    calls = []

    def fake(system, user):
        calls.append(user)
        if "explain a SQL query" in system:
            return {"summary": "Revenue per region.", "steps": ["sum revenue", "group by region"], "caveats": []}, {"model": "fake"}
        if len(calls) == 1:
            return {"answerable": True, "sql": f"DELETE FROM {g}"}, {"model": "fake"}
        return {"answerable": True, "interpretation": "revenue by region", "sql": f"select region, sum(revenue) from {g} group by 1"}, {"model": "fake"}

    monkeypatch.setattr(llm, "chat_json", fake)
    r = client.post("/api/v1/sql/ai/generate", headers=analyst, json={"question": "revenue by region"}).json()
    assert r["sql"].startswith("SELECT") and r["datasets"] == [g] and [a["error"] is None for a in r["attempts"]] == [False, True]
    assert "<catalog>" in calls[0] and "Europe" not in calls[0]  # schema only, never rows
    e = client.post("/api/v1/sql/ai/explain", headers=analyst, json={"sql": f"SELECT region, sum(revenue) FROM {g} GROUP BY 1"}).json()
    assert e["summary"] == "Revenue per region." and len(e["steps"]) == 2
    calls.clear()
    fx = client.post("/api/v1/sql/ai/fix", headers=analyst, json={"sql": f"SELECT regionn FROM {g}", "error": "column regionn not found"}).json()
    assert fx["sql"] and "<error>column regionn not found</error>" in calls[0]


# ── exploration & documentation ──────────────────────────────────────────
def test_profile_and_version_diff(client, analyst, engineer):
    v1 = "id,city,amount,day\n1,Paris,10,2026-01-01\n2,Lyon,20,2026-01-02\n3,Nice,,2026-02-01\n4,Paris,40,2026-02-03\n"
    b = bronze(client, engineer, "shops", v1)
    p = client.get(f"/api/v1/datasets/{b['id']}/profile", headers=engineer).json()
    cols = {c["name"]: c for c in p["columns"]}
    assert p["rows"] == 4 and cols["amount"]["nulls"] == 1 and cols["amount"]["mean"] == pytest.approx(70 / 3)
    assert sum(h["count"] for h in cols["amount"]["histogram"]) == 3 and cols["id"]["unique"]
    assert cols["city"]["top_values"][0] == {"value": "Paris", "count": 2, "pct": 50.0}
    assert [m["month"] for m in cols["day"]["by_month"]] == ["2026-01", "2026-02"]
    bronze(client, engineer, "shops", "id,city,amount,day,channel\n1,Paris,10,2026-01-01,web\n2,Lyon,25,2026-01-02,shop\n5,Lille,50,2026-03-01,web\n")
    d = client.get(f"/api/v1/datasets/{b['id']}/diff?from=1&to=2&keys=id", headers=engineer).json()
    assert d["counts"] == {"added": 1, "removed": 2, "changed": 1, "unchanged": 1} and d["changed_columns"] == {"amount": 1}
    assert d["schema"]["added"] == ["channel"] and d["samples"]["added"][0]["id"] == 5
    nk = client.get(f"/api/v1/datasets/{b['id']}/diff?from=1&to=2", headers=engineer).json()
    assert nk["mode"] == "rows" and nk["counts"]["added"] == 2 and nk["counts"]["removed"] == 3


def test_documentation_glossary_search_and_ai_context(client, analyst, engineer, as_admin, sales, monkeypatch):
    g = sales["gold"]
    r = client.put(f"/api/v1/datasets/{g['id']}/documentation", headers=analyst, json={
        "description": "Monthly revenue per sales region", "tags": ["Finance", "kpi"],
        "columns": {"revenue": "Net revenue in EUR, after discounts", "orders": "Number of completed orders"}})
    assert r.status_code == 200 and r.json()["tags"] == ["finance", "kpi"] and r.json()["column_docs"]["revenue"].startswith("Net revenue")
    assert client.put(f"/api/v1/datasets/{g['id']}/documentation", headers=analyst, json={"columns": {"nope": "x"}}).status_code == 422
    assert [d["id"] for d in client.get("/api/v1/datasets?tag=finance", headers=engineer).json()] == [g["id"]]

    t = client.post("/api/v1/glossary", headers=analyst, json={
        "name": "Net revenue", "definition": "Revenue after discounts and refunds.", "synonyms": ["turnover"],
        "links": [{"dataset": g["qualified_name"], "column": "revenue"}]})
    assert t.status_code == 201, t.text
    assert client.post("/api/v1/glossary", headers=analyst, json={"name": "net REVENUE", "definition": "dup"}).status_code == 409
    assert client.post("/api/v1/glossary", headers=analyst, json={"name": "X", "definition": "y", "links": [{"dataset": "gold.nope"}]}).status_code == 422
    s = client.get("/api/v1/datasets/search/all?q=discounts", headers=analyst).json()
    assert s["datasets"][0]["id"] == g["id"] and "column docs" in s["datasets"][0]["matched"] and s["terms"][0]["name"] == "Net revenue"

    seen = {}

    def fake(system, user):
        seen.setdefault("plan", user)
        return {"answerable": False, "reason": "test", "sql": None}, {"model": "fake"}

    monkeypatch.setattr(llm, "status", lambda: {"reachable": True, "model_available": True, "model": "fake", "url": "x", "error": None})
    monkeypatch.setattr(llm, "chat_json", fake)
    client.post("/api/v1/ai/ask", headers=analyst, json={"question": "What is our turnover by region?"})
    assert "<glossary>" in seen["plan"] and "Revenue after discounts" in seen["plan"]
    assert "Net revenue in EUR, after discounts" in seen["plan"]  # column descriptions reach the planner


def test_favorites(client, analyst, sales):
    q = client.post("/api/v1/sql/saved", headers=analyst, json={"title": "fav", "sql": f"SELECT 1 FROM {sales['gold']['qualified_name']}"}).json()
    assert client.post("/api/v1/favorites", headers=analyst, json={"kind": "query", "ref_id": q["id"]}).status_code == 201
    client.post("/api/v1/favorites", headers=analyst, json={"kind": "query", "ref_id": q["id"]})  # idempotent
    assert client.get("/api/v1/favorites", headers=analyst).json() == [{"kind": "query", "ref_id": q["id"],
                                                                        "created_at": client.get("/api/v1/favorites", headers=analyst).json()[0]["created_at"]}]
    assert client.post("/api/v1/favorites", headers=analyst, json={"kind": "nope", "ref_id": "x"}).status_code == 422
    client.delete(f"/api/v1/favorites/query/{q['id']}", headers=analyst)
    assert client.get("/api/v1/favorites", headers=analyst).json() == []
