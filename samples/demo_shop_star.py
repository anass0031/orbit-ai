"""Star schema of the demo shop: PostgreSQL source → Bronze → Silver → Gold → PostgreSQL warehouse.

    bronze.shop_orders / shop_customers / shop_products
    → silver.orders_clean / customers_clean / products_clean
    → gold.dim_customer (SCD2) · dim_product · dim_date · dim_status · fact_orders · revenue_by_region_month
    → warehouse.* (PostgreSQL) and the "Shop star schema" dashboard

Usage (the stack must be running):  python samples/demo_shop_star.py --url http://localhost:8000 --password <ORBIT_DEMO_PASSWORD> --source-password <DEMO_SOURCE_DB_PASSWORD>
"""
from __future__ import annotations

import argparse
import time

API = "/api/v1"
CUSTOMER_COLUMNS = ["customer_id", "company_name", "email", "segment", "region", "country", "status"]
TRACKED = ["company_name", "email", "segment", "region", "country", "status"]
ORDER_VERSION = """SELECT o.order_id, o.product_id, o.order_date, o.status, o.quantity, o.amount, c.customer_key
FROM input_1 o LEFT JOIN (SELECT *, row_number() OVER (PARTITION BY customer_id ORDER BY valid_from) AS version_no FROM input_2) c
  ON o.customer_id = c.customer_id
 AND (CAST(o.order_date AS TIMESTAMP) >= c.valid_from OR c.version_no = 1)
 AND (c.valid_to IS NULL OR CAST(o.order_date AS TIMESTAMP) < c.valid_to)"""
REVENUE = """SELECT COALESCE(c.region, 'Unknown') AS region, d.year, d.month, round(sum(f.amount), 2) AS revenue, count(*) AS orders
FROM input_1 f LEFT JOIN input_2 c ON f.customer_key = c.customer_key LEFT JOIN input_3 d ON f.date_key = d.date_key
GROUP BY 1, 2, 3"""


def shop_graph(customers: dict, products: dict, orders: dict, publish: bool = True) -> dict:
    def n(i, t, **config):
        return {"id": i, "type": t, "config": config}

    def gold(i, role, **config):
        return n(i, "output", layer="gold", name=i, model_role=role, **config)

    date_key = "CAST(strftime({}, '%Y%m%d') AS BIGINT)"
    nodes = [
        n("customers", "dataset_input", dataset_id=customers["id"]),
        n("customer_columns", "select", columns=[{"name": c} for c in CUSTOMER_COLUMNS]),
        n("customer_history", "scd2", keys=["customer_id"], tracked=TRACKED, target_layer="gold", target_name="dim_customer", effective="run_time"),
        n("customer_key", "surrogate_key", keys=["customer_id", "valid_from"], into="customer_key"),
        gold("dim_customer", "dimension", primary_key=["customer_key"]),
        n("products", "dataset_input", dataset_id=products["id"]),
        n("product_columns", "select", columns=[{"name": c} for c in ("product_id", "name", "category", "unit_price")]),
        n("product_key", "surrogate_key", keys=["product_id"], into="product_key"),
        gold("dim_product", "dimension", primary_key=["product_key"]),
        n("calendar", "date_dimension", start="2020-01-01", end="2030-12-31", holidays="fr"),
        n("calendar_key", "derived_column", columns=[{"name": "date_key", "expression": date_key.format('"date"')}]),
        gold("dim_date", "dimension", primary_key=["date_key"]),
        n("orders", "dataset_input", dataset_id=orders["id"]),
        n("statuses", "sql", query="SELECT DISTINCT status FROM input"),
        n("status_key", "surrogate_key", keys=["status"], into="status_key"),
        gold("dim_status", "dimension", primary_key=["status_key"]),
        n("order_customer", "sql", query=ORDER_VERSION),
        n("order_product", "surrogate_key", keys=["product_id"], into="product_key"),
        n("order_status", "surrogate_key", keys=["status"], into="status_key"),
        n("order_date", "derived_column", columns=[{"name": "date_key", "expression": date_key.format("order_date")}]),
        n("grain", "select", columns=[{"name": c} for c in ("order_id", "customer_key", "product_key", "date_key", "status_key", "quantity", "amount")]),
        gold("fact_orders", "fact", primary_key=["order_id"], relationships=[
            {"column": "customer_key", "dimension": "dim_customer"}, {"column": "product_key", "dimension": "dim_product"},
            {"column": "date_key", "dimension": "dim_date"}, {"column": "status_key", "dimension": "dim_status"}]),
        n("revenue", "sql", query=REVENUE),
        gold("revenue_by_region_month", "mart"),
    ]
    links = [("customers", "customer_columns"), ("customer_columns", "customer_history"), ("customer_history", "customer_key"), ("customer_key", "dim_customer"),
             ("products", "product_columns"), ("product_columns", "product_key"), ("product_key", "dim_product"),
             ("calendar", "calendar_key"), ("calendar_key", "dim_date"),
             ("orders", "statuses"), ("statuses", "status_key"), ("status_key", "dim_status"),
             ("orders", "order_customer"), ("customer_key", "order_customer"), ("order_customer", "order_product"), ("order_product", "order_status"),
             ("order_status", "order_date"), ("order_date", "grain"), ("grain", "fact_orders"),
             ("grain", "revenue"), ("customer_key", "revenue"), ("calendar_key", "revenue"), ("revenue", "revenue_by_region_month")]
    if publish:
        nodes.append(n("warehouse", "warehouse_publish"))
        links += [(t, "warehouse") for t in ("dim_customer", "dim_product", "dim_date", "dim_status", "fact_orders", "revenue_by_region_month")]
    return {"nodes": nodes, "edges": [{"source": a, "target": b} for a, b in links]}


def _ok(r):
    if r.status_code >= 300:
        raise RuntimeError(f"{r.request.method} {r.request.url} → {r.status_code}: {r.text[:400]}")
    return r.json()


def _dataset(client, h, layer, name):
    return next(d for d in _ok(client.get(f"{API}/datasets?layer={layer}", headers=h)) if d["name"] == name)


def _run(client, h, pid):
    run = _ok(client.post(f"{API}/pipelines/{pid}/run", headers=h))
    for _ in range(300):
        run = _ok(client.get(f"{API}/runs/{run['id']}", headers=h))
        if run["status"] in ("succeeded", "failed", "cancelled"):
            break
        time.sleep(1)
    if run["status"] != "succeeded":
        raise RuntimeError(f"Run failed: {run['error_message']}")
    return run


def _pipeline(client, h, name, create):
    found = next((p for p in _ok(client.get(f"{API}/pipelines", headers=h)) if p["name"] == name), None)
    return found["id"] if found else create()["id"]


def _ingest(client, h, source, objects, table, name):
    obj = next(o for o in objects if o["name"] == f"public.{table}")
    job = next((j for j in _ok(client.get(f"{API}/ingestion-jobs", headers=h)) if j["destination_name"] == name), None)
    run = _ok(client.post(f"{API}/ingestion-jobs/{job['id']}/run", headers=h)) if job else _ok(client.post(f"{API}/ingestion-jobs", headers=h, json={
        "source_id": source["id"], "source_object_id": obj["id"], "destination_name": name}))["run"]
    for _ in range(120):
        run = _ok(client.get(f"{API}/ingestion-runs/{run['id']}", headers=h))
        if run["status"] in ("succeeded", "failed"):
            break
        time.sleep(1)
    if run["status"] != "succeeded":
        raise RuntimeError(f"Ingestion of {table} failed: {run['error_message']}")
    return _dataset(client, h, "bronze", name)


def _silver(client, h, bronze, key, target):
    name = f"shop: {target}"
    pid = _pipeline(client, h, name, lambda: _ok(client.post(f"{API}/pipelines/templates/bronze-to-silver", headers=h, json={
        "dataset_id": bronze["id"], "keys": [key], "name": name, "silver_name": target})))
    _run(client, h, pid)
    return _dataset(client, h, "silver", target)


def build(client, h, source_password: str, host: str = "demo-source-db", port: int = 5432) -> dict:
    name = "Demo shop"
    source = next((s for s in _ok(client.get(f"{API}/sources", headers=h)) if s["name"] == name), None)
    if source is None:
        source = _ok(client.post(f"{API}/sources", headers=h, json={"name": name, "connector_type": "postgres", "config": {
            "host": host, "port": port, "database": "shop", "username": "shop_reader", "password": source_password}}))
    _ok(client.post(f"{API}/sources/{source['id']}/test", headers=h))
    objects = _ok(client.post(f"{API}/sources/{source['id']}/discover", headers=h))
    _ok(client.post(f"{API}/sources/{source['id']}/activate", headers=h))
    customers = _silver(client, h, _ingest(client, h, source, objects, "customers", "shop_customers"), "customer_id", "customers_clean")
    products = _silver(client, h, _ingest(client, h, source, objects, "products", "shop_products"), "product_id", "products_clean")
    orders = _silver(client, h, _ingest(client, h, source, objects, "orders", "shop_orders"), "order_id", "orders_clean")
    graph = shop_graph(customers, products, orders)
    pid = _pipeline(client, h, "shop: star schema", lambda: _ok(client.post(f"{API}/pipelines", headers=h, json={"name": "shop: star schema", "graph": graph})))
    _ok(client.put(f"{API}/pipelines/{pid}", headers=h, json={"graph": graph}))
    run = _run(client, h, pid)
    return {"run": run, "pipeline_id": pid, "dashboard": dashboard(client, h)}


DASHBOARD = "Shop star schema"


def dashboard(client, h) -> dict:
    """Demo dashboard: every widget reads the star schema (facts joined to their dimensions)."""
    region = "SELECT dim_customer.region, round(sum(fact_orders.amount), 2) AS revenue FROM gold.fact_orders JOIN gold.dim_customer ON fact_orders.customer_key = dim_customer.customer_key GROUP BY 1 ORDER BY 2 DESC"
    month = "SELECT dim_date.year * 100 + dim_date.month AS period, round(sum(fact_orders.amount), 2) AS revenue FROM gold.fact_orders JOIN gold.dim_date ON fact_orders.date_key = dim_date.date_key GROUP BY 1 ORDER BY 1"
    category = "SELECT dim_product.category, sum(fact_orders.quantity) AS units FROM gold.fact_orders JOIN gold.dim_product ON fact_orders.product_key = dim_product.product_key GROUP BY 1 ORDER BY 2 DESC"
    body = {"title": DASHBOARD, "description": "Built on gold.fact_orders and its dimensions", "widgets": [
        {"title": "Total revenue", "type": "kpi", "source": {"sql": "SELECT round(sum(amount), 2) AS revenue FROM gold.fact_orders"}, "width": 4},
        {"title": "Orders", "type": "kpi", "source": {"sql": "SELECT count(*) AS orders FROM gold.fact_orders"}, "width": 4},
        {"title": "Revenue by region", "type": "bar", "source": {"sql": region}, "x": "region", "y": ["revenue"], "width": 6},
        {"title": "Revenue by month", "type": "line", "source": {"sql": month}, "x": "period", "y": ["revenue"], "width": 6},
        {"title": "Units by category", "type": "pie", "source": {"sql": category}, "x": "category", "y": ["units"], "width": 6}]}
    found = next((d for d in _ok(client.get(f"{API}/dashboards", headers=h)) if d["title"] == DASHBOARD), None)
    return _ok(client.put(f"{API}/dashboards/{found['id']}", headers=h, json=body)) if found else _ok(client.post(f"{API}/dashboards", headers=h, json=body))


if __name__ == "__main__":
    import httpx

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--email", default="engineer@orbit.local")
    ap.add_argument("--password", required=True)
    ap.add_argument("--source-password", required=True)
    args = ap.parse_args()
    with httpx.Client(base_url=args.url, timeout=300) as http:
        token = _ok(http.post(f"{API}/auth/login", json={"email": args.email, "password": args.password}))["access_token"]
        result = build(http, {"Authorization": f"Bearer {token}"}, args.source_password)
    for a in result["run"]["artifacts"]:
        print(a["message"])
