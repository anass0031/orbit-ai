"""New pipeline tools — destinations, ML and AI nodes."""
import csv
import io
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openpyxl
import pytest

from app.core.config import get_settings
from app.services import llm, notify
from tests.conftest import bronze, cleaned
from tests.test_pipeline_tools import chain, node, pipeline, rows, run, validate


# ── fakes ────────────────────────────────────────────────────────────────
class Receiver:
    """Local HTTP endpoint recording every request (REST output, webhooks)."""

    def __init__(self):
        self.requests, self.status = [], 201
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                       "json": json.loads(body or b"null")})
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

            do_POST = do_PUT = do_PATCH = _do  # noqa: N815

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def receiver():
    r = Receiver()
    yield r
    r.server.shutdown()


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, *a):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setattr(notify.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.test")
    return FakeSMTP.sent


def test_export_files_and_download(client, engineer, analyst, sales):
    g = {"nodes": [node("in", "dataset_input", dataset_id=sales["gold"]["id"]),
                   node("c", "export_file", format="csv", filename="revenue_{{run_date}}"),
                   node("x", "export_file", format="xlsx", filename="revenue"),
                   node("j", "export_file", format="json", filename="revenue")],
         "edges": [{"source": "in", "target": t} for t in ("c", "x", "j")]}
    d = run(client, engineer, pipeline(client, engineer, g)["id"], params={"run_date": "2026-03-31"})
    arts = d["artifacts"]
    assert [a["status"] for a in arts] == ["succeeded"] * 3 and arts[0]["details"]["filename"] == "revenue_2026-03-31.csv"
    n = sales["gold"]["row_count"]
    r = client.get(f"/api/v1/pipelines/runs/{d['id']}/artifacts/0/download", headers=analyst)  # analysts read runs
    assert r.status_code == 200 and "revenue_2026-03-31.csv" in r.headers["content-disposition"]
    assert len(list(csv.DictReader(io.StringIO(r.text)))) == n
    wb = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/v1/pipelines/runs/{d['id']}/artifacts/1/download", headers=analyst).content))
    assert wb.active.max_row == n + 1
    assert len(client.get(f"/api/v1/pipelines/runs/{d['id']}/artifacts/2/download", headers=analyst).json()) == n
    assert client.get(f"/api/v1/pipelines/runs/{d['id']}/artifacts/9/download", headers=analyst).status_code == 404


def test_rest_output_batches_errors_and_blocked_hosts(client, engineer, receiver):
    b = bronze(client, engineer, "tickets", "id,title\n" + "\n".join(f"{i},Ticket {i}" for i in range(1, 11)) + "\n")
    g = {"nodes": [node("in", "dataset_input", dataset_id=b["id"]),
                   node("o", "output", layer="silver", name="tickets_sent"),
                   node("r", "rest_output", url=f"{receiver.url}/ingest", batch_size=4, wrapper_key="records",
                        headers=[{"name": "X-Run-Date", "value": "{{run_date}}"}])],
         "edges": [{"source": "in", "target": "o"}, {"source": "in", "target": "r"}]}
    p = pipeline(client, engineer, cleaned(g, ["id"]))
    d = run(client, engineer, p["id"], params={"run_date": "2026-05-01"})
    assert [len(x["json"]["records"]) for x in receiver.requests] == [4, 4, 2]
    assert receiver.requests[0]["headers"]["X-Run-Date"] == "2026-05-01" and receiver.requests[0]["json"]["records"][0]["title"] == "Ticket 1"
    assert d["artifacts"][0]["details"]["requests"] == 3

    receiver.status = 500
    failed = run(client, engineer, p["id"], ok=False)
    assert failed["status"] == "failed" and failed["error_class"] == "destination_failed" and failed["artifacts"][0]["status"] == "failed"
    _, ds = rows(client, engineer, "silver", "tickets_sent")
    assert ds["current_version"] == 2  # the dataset output was written before the delivery failed

    g["nodes"][2]["config"]["on_error"] = "warn"
    client.put(f"/api/v1/pipelines/{p['id']}", headers=engineer, json={"graph": g})
    warned = run(client, engineer, p["id"])
    assert warned["artifacts"][0]["status"] == "failed" and "HTTP 500" in warned["artifacts"][0]["message"]

    g["nodes"][2]["config"].update(url="http://169.254.169.254/latest/meta-data", on_error="fail")
    client.put(f"/api/v1/pipelines/{p['id']}", headers=engineer, json={"graph": g})
    blocked = run(client, engineer, p["id"], ok=False)
    assert "link-local" in blocked["error_message"] and len(receiver.requests) < 10


def test_email_report(client, engineer, sales, smtp, monkeypatch):
    g = chain(node("in", "dataset_input", dataset_id=sales["gold"]["id"]),
              node("e", "email_report", to="boss@example.com, team@example.com", subject="Revenue {{run_date}}", include="both",
                   max_rows=5, message="Monthly revenue by region"))
    assert any("Invalid email" in i["message"] for i in validate(client, engineer, chain(
        node("in", "dataset_input", dataset_id=sales["gold"]["id"]), node("e", "email_report", to="not-an-email")))["issues"])
    d = run(client, engineer, pipeline(client, engineer, g)["id"], params={"run_date": "2026-04-30"})
    assert d["artifacts"][0]["status"] == "succeeded" and len(smtp) == 1
    msg = smtp[0]
    assert msg["Subject"] == "Revenue 2026-04-30" and msg["To"] == "boss@example.com, team@example.com"
    parts = list(msg.iter_attachments())
    assert parts and parts[0].get_filename().endswith(".csv")
    html = next(p for p in msg.walk() if p.get_content_type() == "text/html").get_content()
    assert html.count("<tr>") == 6 and "Monthly revenue by region" in html  # header + 5 rows

    monkeypatch.setattr(get_settings(), "smtp_host", "")
    d = run(client, engineer, pipeline(client, engineer, g)["id"], ok=False)
    assert "E-mail is not configured" in d["error_message"]


def test_saved_query_refresh_and_dashboard(client, engineer, analyst, as_admin, sales):
    sql = f"SELECT region, round(sum(revenue), 2) AS revenue FROM {sales['gold']['qualified_name']} GROUP BY 1 ORDER BY 2 DESC"
    q = client.post("/api/v1/sql/saved", headers=analyst, json={"title": "Revenue leaderboard", "sql": sql}).json()
    g = chain(node("in", "dataset_input", dataset_id=sales["gold"]["id"]), node("r", "saved_query_refresh", saved_query_id=q["id"]))
    p = pipeline(client, engineer, g, name="nightly gold")
    run(client, engineer, p["id"])
    saved = next(x for x in client.get("/api/v1/sql/saved", headers=analyst).json() if x["id"] == q["id"])
    assert saved["refreshed_by"] == "nightly gold" and saved["last_result"]["row_count"] == 4
    assert [c["name"] for c in saved["last_result"]["columns"]] == ["region", "revenue"]
    dash = client.get("/api/v1/dashboard", headers=as_admin).json()
    assert dash["refreshed_queries"][0]["title"] == "Revenue leaderboard" and len(dash["refreshed_queries"][0]["rows"]) == 4


def test_ai_summary_grounded_and_unavailable(client, engineer, as_admin, sales, monkeypatch):
    def fake(system, user):
        data = json.loads(user.split('">', 1)[1].split("</data>")[0])
        top = max(data, key=lambda r: r[2])
        return {"summary": f"The best month-region is {top[0]} with {top[2]:,.2f} in revenue.", "key_points": [f"{len(data)} rows"]}, {"model": "fake"}

    monkeypatch.setattr(llm, "chat_json", fake)
    g = chain(node("in", "dataset_input", dataset_id=sales["gold"]["id"]),
              node("a", "ai_summary", instructions="Which region and month sold the most?", notify=True, roles=["admin"]))
    p = pipeline(client, engineer, g)
    d = run(client, engineer, p["id"])
    art = d["artifacts"][0]
    assert art["status"] == "succeeded" and art["details"]["grounding"]["status"] == "verified" and "revenue" in art["details"]["summary"]
    notes = client.get("/api/v1/notifications", headers=as_admin).json()
    assert notes["unread"] >= 1 and notes["items"][0]["title"].startswith("AI summary")

    def down(*_):
        raise llm.LlmUnavailable("Ollama is not reachable")

    monkeypatch.setattr(llm, "chat_json", down)
    d = run(client, engineer, p["id"])  # on_error defaults to "warn" for the AI summary
    assert d["status"] == "succeeded" and d["artifacts"][0]["status"] == "failed" and "not reachable" in d["artifacts"][0]["message"]


def test_ml_scoring_and_retraining(client, engineer, analyst, sales):
    b = sales["silver"]
    common = dict(dataset_id=b["id"], task="regression", target="amount", features=["quantity", "unit_price", "segment", "category"],
                  split={"strategy": "random", "test_size": 0.25, "random_state": 7})
    rf = client.post("/api/v1/ml/experiments", headers=analyst, json={**common, "model_type": "random_forest_regressor", "params": {"n_estimators": 60}}).json()
    ridge = client.post("/api/v1/ml/experiments", headers=analyst, json={**common, "model_type": "ridge_regression"}).json()
    mv = client.post(f"/api/v1/ml/experiments/{rf['id']}/register", headers=analyst, json={"name": "amount_model"}).json()
    client.post(f"/api/v1/ml/models/{mv['id']}/stage", headers=analyst, json={"stage": "production"})

    score = chain(node("in", "dataset_input", dataset_id=b["id"]), node("m", "ml_scoring", model_name="amount_model"),
                  node("o", "output", layer="gold", name="sales_scored"))
    d = run(client, engineer, pipeline(client, engineer, score)["id"])
    assert "amount_model v1 (production)" in d["node_status"]["m"]["message"]
    out, _ = rows(client, engineer, "gold", "sales_scored", limit=500)
    err = sum(abs(r["prediction"] - r["amount"]) for r in out) / len(out)
    assert err < 0.5 * sum(abs(r["amount"] - sum(x["amount"] for x in out) / len(out)) for r in out) / len(out)
    missing = chain(node("in", "dataset_input", dataset_id=sales["gold"]["id"]), node("m", "ml_scoring", model_name="amount_model"),
                    node("o", "output", layer="gold", name="x"))
    assert any("needs column(s)" in i["message"] for i in validate(client, engineer, missing)["issues"])

    train = {"nodes": [node("in", "dataset_input", dataset_id=b["id"]), node("o", "output", layer="silver", name="sales_training"),
                       node("t", "ml_train", experiment_id=ridge["id"], model_name="amount_model", promote="staging")],
             "edges": [{"source": "in", "target": "o"}, {"source": "o", "target": "t"}]}
    p = pipeline(client, engineer, train)
    d = run(client, engineer, p["id"])
    assert d["artifacts"][0]["details"]["registered"] is False and "not better" in d["artifacts"][0]["message"]  # ridge < forest
    train["nodes"][2]["config"].update(experiment_id=rf["id"], model_name="amount_model_nightly", promote="production")
    client.put(f"/api/v1/pipelines/{p['id']}", headers=engineer, json={"graph": train})
    d = run(client, engineer, p["id"])
    art = d["artifacts"][0]["details"]
    assert art["registered"] and art["stage"] == "production" and art["dataset"].startswith("silver.sales_training v")
    models = {m["name"]: m for m in client.get("/api/v1/ml/models", headers=analyst).json()}
    assert models["amount_model_nightly"]["versions"][0]["stage"] == "production"
    bad = {**train, "edges": [{"source": "in", "target": "t"}, {"source": "in", "target": "o"}]}
    assert any("after a Dataset output" in i["message"] for i in validate(client, engineer, bad)["issues"])


# ── with the demo containers (skipped otherwise) ─────────────────────────
def _pg():
    cfg = {"host": "localhost", "port": int(os.environ.get("DEMO_SOURCE_HOST_PORT", "5434")), "database": "shop",
           "username": "shop_reader", "password": os.environ.get("DEMO_SOURCE_DB_PASSWORD", "")}
    try:
        import psycopg

        psycopg.connect(host=cfg["host"], port=cfg["port"], dbname="shop", user=cfg["username"], password=cfg["password"],
                        connect_timeout=3).close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"demo Postgres not reachable: {exc}")
    return cfg


def test_database_output_upsert_into_postgres(client, engineer):
    import psycopg

    cfg = _pg()
    table = f"orbit_out_{uuid.uuid4().hex[:8]}"
    src = client.post("/api/v1/sources", headers=engineer, json={"name": "Shop writer", "connector_type": "postgres", "config": cfg}).json()
    assert client.post(f"/api/v1/sources/{src['id']}/test", headers=engineer).json()["ok"]
    client.post(f"/api/v1/sources/{src['id']}/activate", headers=engineer)
    b = bronze(client, engineer, "kpis", "region,revenue\nEurope,10.5\nAPAC,20\n")
    g = chain(node("in", "dataset_input", dataset_id=b["id"]),
              node("d", "database_output", source_id=src["id"], table=table, mode="upsert", keys=["region"]))
    assert any("not allowed" in i["message"] for i in validate(client, engineer, g)["issues"])  # write access is off by default
    assert client.post(f"/api/v1/sources/{src['id']}/write-access", headers=engineer, json={"enabled": True}).json()["write_enabled"]
    p = pipeline(client, engineer, g)
    try:
        run(client, engineer, p["id"])
        bronze(client, engineer, "kpis", "region,revenue\nEurope,99\nLATAM,5\n")
        d = run(client, engineer, p["id"])
        assert "upsert" in d["artifacts"][0]["message"]
        with psycopg.connect(host=cfg["host"], port=cfg["port"], dbname="shop", user=cfg["username"], password=cfg["password"]) as con:
            got = dict(con.execute(f"SELECT region, revenue FROM public.{table} ORDER BY region").fetchall())
        assert got == {"APAC": 20.0, "Europe": 99.0, "LATAM": 5.0}
    finally:
        with psycopg.connect(host=cfg["host"], port=cfg["port"], dbname="shop", user=cfg["username"], password=cfg["password"],
                             autocommit=True) as con:
            con.execute(f"DROP TABLE IF EXISTS public.{table}")


def test_kafka_output(client, engineer):
    import confluent_kafka as ck

    try:
        ck.admin.AdminClient({"bootstrap.servers": get_settings().kafka_bootstrap, "socket.timeout.ms": 3000}).list_topics(timeout=4)
    except Exception:  # noqa: BLE001
        pytest.skip("Kafka broker not reachable (docker compose up -d kafka)")
    topic = f"orbit.test.out_{uuid.uuid4().hex[:8]}"
    b = bronze(client, engineer, "alerts", "id,level\n1,high\n2,low\n3,high\n")
    g = chain(node("in", "dataset_input", dataset_id=b["id"]), node("k", "kafka_output", topic=topic, key_column="id"))
    d = run(client, engineer, pipeline(client, engineer, g)["id"])
    assert d["artifacts"][0]["details"]["messages"] == 3
    c = ck.Consumer({"bootstrap.servers": get_settings().kafka_bootstrap, "group.id": f"t-{uuid.uuid4().hex}", "auto.offset.reset": "earliest"})
    c.subscribe([topic])
    got = []
    for _ in range(40):
        m = c.poll(0.5)
        if m is not None and not m.error():
            got.append(json.loads(m.value()))
        if len(got) == 3:
            break
    c.close()
    assert sorted(x["id"] for x in got) == [1, 2, 3]
