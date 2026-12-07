"""Analyst features — scheduled reports & data alerts, ML (predict, batch scoring, AutoML, cross-validation), AI analyst upgrades."""
import json
from datetime import timedelta

import pytest

from app.core.config import get_settings
from app.db.base import utcnow
from app.db.session import session_scope
from app.services import llm, notify, subscriptions
from tests.test_pipeline_destinations import FakeSMTP


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.test")
    return FakeSMTP.sent


def tick(now):
    with session_scope() as db:
        return subscriptions.tick(db, now)


# ── reports & alerts ─────────────────────────────────────────────────────
def test_scheduled_report_by_email(client, analyst, sales, smtp):
    g = sales["gold"]["qualified_name"]
    q = client.post("/api/v1/sql/saved", headers=analyst, json={"title": "Revenue by region",
                                                               "sql": f"SELECT region, round(sum(revenue), 2) AS revenue FROM {g} GROUP BY 1 ORDER BY 2 DESC"}).json()
    bad = client.post("/api/v1/reports", headers=analyst, json={"kind": "report", "title": "x", "saved_query_id": q["id"],
                                                               "channels": {"emails": ["nope"]}})
    assert bad.status_code == 422
    r = client.post("/api/v1/reports", headers=analyst, json={
        "kind": "report", "title": "Weekly revenue", "saved_query_id": q["id"],
        "schedule": {"kind": "weekly", "time": "07:00", "weekdays": [1]}, "channels": {"emails": ["boss@example.com"], "format": "both"}})
    assert r.status_code == 201, r.text
    rep = r.json()
    assert rep["schedule_text"] == "Mon at 07:00 UTC" and rep["next_run_at"]
    due = utcnow() + timedelta(days=8)
    assert tick(due) == 1
    msg = smtp[0]
    assert msg["Subject"] == "[ORBIT] Weekly revenue" and msg["To"] == "boss@example.com" and list(msg.iter_attachments())
    out = client.get("/api/v1/reports", headers=analyst).json()[0]
    assert out["last_status"] == "sent" and out["history"][0]["value"] == "4 row(s)"
    assert client.get("/api/v1/notifications", headers=analyst).json()["items"][0]["title"] == "Weekly revenue"
    assert tick(due) == 0  # next run moved forward


def test_data_alert_fires_once_and_recovers(client, analyst, engineer, sales):
    g = sales["gold"]["qualified_name"]
    q = client.post("/api/v1/sql/saved", headers=analyst, json={"title": "Revenue of {{region}}",
                                                               "sql": f"SELECT sum(revenue) AS revenue FROM {g} WHERE region = {{{{region}}}}"}).json()
    total = client.post("/api/v1/sql/execute", headers=analyst, json={"sql": f"SELECT sum(revenue) FROM {g} WHERE region = 'Europe'"}).json()["rows"][0][0]
    a = client.post("/api/v1/reports", headers=analyst, json={
        "kind": "alert", "title": "Europe below target", "saved_query_id": q["id"], "params": {"region": "Europe"},
        "condition": {"column": "revenue", "op": "<", "value": total + 1}, "schedule": {"kind": "interval", "every_minutes": 15}}).json()
    assert client.get("/api/v1/reports", headers=engineer).json() == []  # private to its owner
    r1 = client.post(f"/api/v1/reports/{a['id']}/run", headers=analyst).json()
    assert r1["result"]["status"] == "triggered" and r1["report"]["triggered"]
    r2 = client.post(f"/api/v1/reports/{a['id']}/run", headers=analyst).json()
    assert r2["result"]["status"] == "triggered" and "channels" not in r2["result"]  # notified once only
    client.put(f"/api/v1/reports/{a['id']}", headers=analyst, json={"condition": {"column": "revenue", "op": "<", "value": 1}})
    r3 = client.post(f"/api/v1/reports/{a['id']}/run", headers=analyst).json()
    assert r3["result"]["status"] == "ok"
    titles = [n["title"] for n in client.get("/api/v1/notifications", headers=analyst).json()["items"]]
    assert titles.count("Alert: Europe below target") == 1
    # a condition that recovers sends a "recovered" message
    client.put(f"/api/v1/reports/{a['id']}", headers=analyst, json={"condition": {"column": "revenue", "op": ">", "value": 0}})
    client.post(f"/api/v1/reports/{a['id']}/run", headers=analyst)
    client.put(f"/api/v1/reports/{a['id']}", headers=analyst, json={"condition": {"column": "revenue", "op": ">", "value": 0}})
    with session_scope() as db:
        from app.models import Subscription

        db.get(Subscription, a["id"]).triggered = True
    client.put(f"/api/v1/reports/{a['id']}", headers=analyst, json={"enabled": True})
    with session_scope() as db:
        from app.models import Subscription

        s = db.get(Subscription, a["id"])
        s.triggered, s.condition = True, {"column": "revenue", "op": "<", "value": 1}
    rec = client.post(f"/api/v1/reports/{a['id']}/run", headers=analyst).json()
    assert rec["result"]["status"] == "ok" and rec["result"]["channels"]
    assert "Recovered: Europe below target" in [n["title"] for n in client.get("/api/v1/notifications", headers=analyst).json()["items"]]
    bad = client.post("/api/v1/reports", headers=analyst, json={"kind": "alert", "title": "x", "saved_query_id": q["id"], "params": {"region": "EU"},
                                                               "condition": {"op": ">"}})
    assert bad.status_code == 422 and bad.json()["error"]["details"][0]["field"] == "condition.column"
    rows = client.post("/api/v1/reports", headers=analyst, json={"kind": "alert", "title": "any rows", "saved_query_id": q["id"],
                                                                "params": {"region": "Atlantis"}, "condition": {"op": "rows=0"}}).json()
    assert client.post(f"/api/v1/reports/{rows['id']}/run", headers=analyst).json()["result"]["status"] == "ok"  # one NULL row


def test_dashboard_report(client, analyst, sales, smtp):
    g = sales["gold"]["qualified_name"]
    d = client.post("/api/v1/dashboards", headers=analyst, json={"title": "Board", "widgets": [
        {"title": "By region", "type": "bar", "source": {"sql": f"SELECT region, sum(revenue) AS r FROM {g} GROUP BY 1"}}]}).json()
    rep = client.post("/api/v1/reports", headers=analyst, json={"kind": "report", "title": "Board report", "dashboard_id": d["id"],
                                                               "channels": {"emails": ["team@example.com"], "format": "table", "in_app": False}}).json()
    res = client.post(f"/api/v1/reports/{rep['id']}/run", headers=analyst).json()
    assert res["result"]["status"] == "sent" and "By region" in next(p for p in smtp[0].walk() if p.get_content_type() == "text/html").get_content()


# ── ML ───────────────────────────────────────────────────────────────────
def test_predict_score_automl_and_cv(client, analyst, engineer, sales):
    b = sales["silver"]
    common = dict(dataset_id=b["id"], task="regression", target="amount", features=["quantity", "unit_price", "segment", "category"])
    e = client.post("/api/v1/ml/experiments", headers=analyst, json={**common, "model_type": "random_forest_regressor",
                                                                     "split": {"cv_folds": 3, "random_state": 1}}).json()
    e = client.get(f"/api/v1/ml/experiments/{e['id']}", headers=analyst).json()
    m = e["metrics"]
    assert m["cv_folds"] == 3 and m["cv_metric"] == "r2" and len(m["cv_scores"]) == 3 and m["cv_mean"] > 0.7
    assert client.post("/api/v1/ml/experiments", headers=analyst, json={**common, "model_type": "ridge_regression",
                                                                        "split": {"cv_folds": 20}}).status_code == 422
    mv = client.post(f"/api/v1/ml/experiments/{e['id']}/register", headers=analyst, json={"name": "amount_model"}).json()

    p = client.post(f"/api/v1/ml/models/{mv['id']}/predict", headers=engineer, json={"rows": [
        {"quantity": "2", "unit_price": "300", "segment": "Enterprise", "category": "Services"},
        {"quantity": 2, "unit_price": 300, "segment": "SMB", "category": "Services"}]}).json()
    ent, smb = (x["prediction"] for x in p["predictions"])
    assert abs(ent - 600) < 150 and smb < ent  # SMB pays 0.7× in the generated data
    miss = client.post(f"/api/v1/ml/models/{mv['id']}/predict", headers=analyst, json={"rows": [{"quantity": 1}]})
    assert miss.status_code == 422 and "unit_price" in miss.json()["error"]["message"]

    assert client.post(f"/api/v1/ml/models/{mv['id']}/score", headers=engineer, json={"dataset_id": b["id"], "output_name": "x"}).status_code == 403
    s = client.post(f"/api/v1/ml/models/{mv['id']}/score", headers=analyst, json={"dataset_id": b["id"], "output_name": "sales_scored"}).json()
    assert s["qualified_name"] == "gold.sales_scored" and s["rows"] == b["row_count"]
    rows = client.get(f"/api/v1/datasets/{s['dataset_id']}/preview?limit=50", headers=analyst).json()["rows"]
    assert all("prediction" in r for r in rows)

    auto = client.post("/api/v1/ml/automl", headers=analyst, json={**common, "task": "classification", "target": "segment",
                                                                   "features": ["amount", "quantity", "unit_price"]}).json()
    assert len(auto["experiments"]) == 3 and auto["metric"] == "f1_macro" and auto["group"].startswith("AutoML")
    best = max((x for x in auto["experiments"] if x["status"] == "succeeded"), key=lambda x: x["metrics"]["f1_macro"])
    assert auto["leader_id"] == best["id"]


# ── AI analyst upgrades ──────────────────────────────────────────────────
def test_follow_ups_feedback_and_stats(client, analyst, engineer, sales, monkeypatch):
    g = sales["gold"]["qualified_name"]
    monkeypatch.setattr(llm, "status", lambda: {"reachable": True, "model_available": True, "model": "fake", "url": "x", "error": None})
    replies = [{"answerable": True, "sql": f"SELECT region, sum(revenue) AS revenue FROM {g} GROUP BY 1 ORDER BY 2 DESC",
                "chart": {"type": "bar", "x": "region", "y": ["revenue"]}}]

    def fake(system, user):
        if replies:
            return replies.pop(0), {"model": "fake", "ms": 10}
        rows = json.loads(user.split('">', 1)[1].split("</result>")[0])
        return {"answer": f"{rows[0]['region']} leads.", "key_findings": [], "caveats": [],
                "follow_ups": ["How did it change last month?", "Which segment drives it?", "x" * 500, "extra"]}, {"model": "fake", "ms": 20}

    monkeypatch.setattr(llm, "chat_json", fake)
    msg = client.post("/api/v1/ai/ask", headers=analyst, json={"question": "Which region sells the most?"}).json()["message"]
    fu = msg["payload"]["follow_ups"]
    assert len(fu) == 3 and fu[0] == "How did it change last month?" and len(fu[2]) == 160
    assert client.post(f"/api/v1/ai/messages/{msg['id']}/feedback", headers=engineer, json={"rating": "up"}).status_code == 404  # not theirs
    assert client.post(f"/api/v1/ai/messages/{msg['id']}/feedback", headers=analyst, json={"rating": "meh"}).status_code == 422
    fb = client.post(f"/api/v1/ai/messages/{msg['id']}/feedback", headers=analyst, json={"rating": "down", "comment": "wrong period"}).json()
    assert fb["feedback"]["rating"] == "down" and fb["feedback"]["comment"] == "wrong period"
    st = client.get("/api/v1/ai/stats", headers=analyst).json()
    assert st["answers"] == 1 and st["by_kind"] == {"answer": 1} and st["feedback"] == {"up": 0, "down": 1} and st["verified_share"] is not None

    # "Add to dashboard" from an answer: the generated SQL becomes a widget
    d = client.post("/api/v1/dashboards", headers=analyst, json={"title": "From AI"}).json()
    w = client.post(f"/api/v1/dashboards/{d['id']}/widgets", headers=analyst, json={
        "title": "Which region sells the most?", "type": "bar", "source": {"sql": msg["payload"]["sql"]}, "x": "region", "y": ["revenue"]}).json()
    data = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=analyst, json={}).json()
    assert data["widgets"][w["widgets"][0]["id"]]["row_count"] == 4
