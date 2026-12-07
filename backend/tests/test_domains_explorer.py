"""Data domains (catalogue organised by business group) and the BI explorer over Gold tables."""
from tests.conftest import bronze
from tests.test_gold_models import analysis, generate, gold, shop


def domains_by_name(client, h) -> dict:
    return {d["name"]: d for d in client.get("/api/v1/domains", headers=h).json()}


def catalog(client, h) -> dict:
    r = client.get("/api/v1/domains/catalog", headers=h)
    assert r.status_code == 200, r.text
    return {d["qualified_name"]: d for d in r.json()["datasets"]}


def star(client, h) -> dict:
    shop(client, h)
    generate(client, h, analysis(client, h)["models"][0]["id"])
    return gold(client, h)


# ── domains ──
def test_domain_crud_and_rights(client, engineer, analyst):
    r = client.post("/api/v1/domains", headers=engineer, json={"name": "Ventes boutique", "description": "Shop sales"})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["color"] in ("purple", "cyan", "green", "amber", "red", "blue", "pink", "slate")
    assert client.post("/api/v1/domains", headers=engineer, json={"name": "ventes BOUTIQUE"}).status_code == 409
    assert client.post("/api/v1/domains", headers=engineer, json={"name": "X", "color": "neon"}).status_code == 422
    assert client.post("/api/v1/domains", headers=analyst, json={"name": "Nope"}).status_code == 403
    assert client.get("/api/v1/domains", headers=analyst).status_code == 200  # analysts read domains
    r = client.patch(f"/api/v1/domains/{d['id']}", headers=engineer, json={"name": "Sales", "color": "green"})
    assert r.status_code == 200 and r.json()["name"] == "Sales" and r.json()["color"] == "green"
    b = bronze(client, engineer, "raw_things", "id,label\n1,a\n2,b\n")
    assert client.post("/api/v1/domains/assign", headers=engineer, json={"dataset_ids": [b["id"]], "domain_id": d["id"]}).status_code == 200
    assert catalog(client, engineer)["bronze.raw_things"]["domain_id"] == d["id"]
    assert client.delete(f"/api/v1/domains/{d['id']}", headers=engineer).status_code == 204
    assert catalog(client, engineer)["bronze.raw_things"]["domain_id"] is None  # the dataset is kept, without a domain


def test_new_silver_and_gold_inherit_the_domain_of_what_they_are_built_from(client, engineer):
    shop(client, engineer)  # bronze raw_* → silver tables
    cat = catalog(client, engineer)
    d = client.post("/api/v1/domains", headers=engineer, json={"name": "Shop"}).json()
    raw = [v["id"] for k, v in cat.items() if k.startswith("bronze.")]
    r = client.post("/api/v1/domains/assign", headers=engineer, json={"dataset_ids": raw, "domain_id": d["id"], "follow_lineage": True})
    assert r.status_code == 200 and "silver.orders" in r.json()["moved"]  # following the lineage moves Silver too
    generate(client, engineer, analysis(client, engineer)["models"][0]["id"])  # Gold written after: inherits
    cat = catalog(client, engineer)
    assert cat["gold.fact_orders"]["domain_id"] == d["id"] and cat["gold.dim_customers"]["domain_id"] == d["id"]
    assert "silver.orders" in cat["gold.fact_orders"]["built_from"]
    stats = domains_by_name(client, engineer)["Shop"]
    assert stats["layers"]["bronze"] == 6 and stats["layers"]["silver"] == 6 and stats["layers"]["gold"] >= 6


def test_organize_groups_linked_datasets_and_proposes_names(client, engineer):
    star(client, engineer)
    bronze(client, engineer, "raw_weather", "day,temp\n2026-01-01,12\n")  # unrelated table: its own group
    plan = client.post("/api/v1/domains/organize", headers=engineer, json={"apply": False}).json()
    assert plan["applied"] is False and len(plan["new"]) == 2
    shop_group = next(p for p in plan["new"] if "gold.fact_orders" in p["datasets"])
    assert {"bronze.raw_orders", "silver.orders", "gold.dim_customers"} <= set(shop_group["datasets"])
    assert any(p["datasets"] == ["bronze.raw_weather"] and p["name"] == "Weather" for p in plan["new"])
    assert client.get("/api/v1/domains", headers=engineer).json() == []  # a plan changes nothing
    client.post("/api/v1/domains/organize", headers=engineer, json={"apply": True})
    cat = catalog(client, engineer)
    assert all(v["domain_id"] for v in cat.values())
    assert cat["gold.fact_orders"]["domain_id"] == cat["bronze.raw_orders"]["domain_id"] != cat["bronze.raw_weather"]["domain_id"]
    # a later run only extends existing domains
    bronze(client, engineer, "raw_weather", "day,temp\n2026-01-02,13\n")
    assert client.post("/api/v1/domains/organize", headers=engineer, json={"apply": False}).json()["new"] == []


def test_catalog_respects_dataset_access_rules(client, engineer, analyst):
    shop(client, engineer)
    names = set(catalog(client, analyst))
    assert names and not any(n.startswith("bronze.") for n in names)  # rule R4: analysts do not see Bronze


# ── explorer ──
def q(client, h, ds_id: str, body: dict, status: int = 200) -> dict:
    r = client.post(f"/api/v1/explore/{ds_id}/query", headers=h, json=body)
    assert r.status_code == status, r.text
    return r.json()


def test_fields_include_every_column_of_the_linked_dimensions(client, engineer):
    g = star(client, engineer)
    f = client.get(f"/api/v1/explore/{g['fact_order_items']['id']}/fields", headers=engineer).json()
    ids = {x["id"]: x for x in f["fields"]}
    assert ids["quantity"]["kind"] == "measure" and ids["__rows"]["kind"] == "measure"
    assert "customer.city" in ids and "customer.segment" in ids and ids["customer.city"]["kind"] == "dimension"
    assert "product.category_name" in ids  # star: category folded into the product dimension
    assert any(x["date"] for x in f["fields"])  # the calendar is there
    assert not any(k.endswith("_key") for k in ids)  # surrogate keys are never offered
    listing = client.get("/api/v1/explore/datasets", headers=engineer).json()
    assert listing[0]["layer"] == "gold" and listing[0]["model_role"] == "fact"


def test_three_dimensions_measure_by_month_by_city_by_category(client, engineer):
    g = star(client, engineer)
    fid = g["fact_order_items"]["id"]
    fields = {x["id"]: x for x in client.get(f"/api/v1/explore/{fid}/fields", headers=engineer).json()["fields"]}
    date_field = next(k for k, v in fields.items() if v["date"])
    res = q(client, engineer, fid, {"dimensions": [{"field": date_field, "grain": "month"}, {"field": "customer.city"}, {"field": "product.category_name"}],
                                    "measures": [{"field": "unit_price", "aggregation": "sum"}, {"field": "__rows"}]})
    assert len(res["dimensions"]) == 3 and res["measures"] == ["Sum of unit price", "Rows"] and not res["truncated"]
    rows = [dict(zip([c["name"] for c in res["columns"]], r, strict=True)) for r in res["rows"]]
    month, city, cat = res["dimensions"]
    assert {r[month] for r in rows} == {"2026-01", "2026-02", "2026-03"}
    jan = {(r[city], r[cat]): r["Sum of unit price"] for r in rows if r[month] == "2026-01"}
    assert jan == {("Paris", "Laptops"): 900, ("Lyon", "Laptops"): 1200}
    assert [r[month] for r in rows] == sorted(r[month] for r in rows)  # time axis in order
    assert sum(r["Rows"] for r in rows) == 6
    assert "GROUP BY 1, 2, 3" in res["sql"] and "gold." in res["sql"]


def test_filters_sort_limit_and_values(client, engineer):
    g = star(client, engineer)
    fid = g["fact_orders"]["id"]
    vals = client.get(f"/api/v1/explore/{fid}/values?field=customer.city", headers=engineer).json()["values"]
    assert {v["value"] for v in vals} >= {"Paris", "Rabat", "Unknown"}  # customer 9 is unknown
    assert client.get(f"/api/v1/explore/{fid}/values?field=customer.city&q=ra", headers=engineer).json()["values"][0]["value"] == "Rabat"
    res = q(client, engineer, fid, {"dimensions": [{"field": "customer.customer_name"}], "measures": [{"field": "total"}],
                                    "filters": [{"field": "customer.city", "op": "in", "values": ["Paris", "Lyon"]}]})
    assert res["rows"] == [["Alice Martin", 1970], ["Bob Durand", 1200]]  # biggest first
    res = q(client, engineer, fid, {"dimensions": [{"field": "customer.customer_name"}], "measures": [{"field": "total"}],
                                    "filters": [{"field": "total", "op": "gte", "value": 1000}], "sort": {"by": "Sum of total", "direction": "asc"}, "limit": 1})
    assert res["rows"] == [["Alice Martin", 1070]] and res["sql"].endswith("LIMIT 1") and res["truncated"]  # Bob was cut by the limit
    kpi = q(client, engineer, fid, {"measures": [{"field": "total", "aggregation": "avg"}, {"field": "customer.customer_name", "aggregation": "count_distinct"}]})
    assert kpi["rows"] == [[848.0, 4]]


def test_explorer_rejects_bad_requests_and_injection(client, engineer):
    g = star(client, engineer)
    fid = g["fact_orders"]["id"]
    q(client, engineer, fid, {}, 422)
    q(client, engineer, fid, {"dimensions": [{"field": "nope"}]}, 422)
    q(client, engineer, fid, {"measures": [{"field": "customer.city", "aggregation": "sum"}]}, 422)  # cannot sum a text
    q(client, engineer, fid, {"measures": [{"field": "total"}], "filters": [{"field": "total", "op": "gt", "value": "1; DROP TABLE x"}]}, 422)
    evil = "x') OR 1=1 --"
    res = q(client, engineer, fid, {"measures": [{"field": "__rows"}], "filters": [{"field": "customer.city", "op": "in", "values": [evil]}]})
    assert res["rows"] == [[0]]  # the quote is escaped: it is just a city nobody lives in


def test_explorer_follows_dataset_rights_and_saves_to_a_dashboard(client, engineer, analyst, as_admin):
    g = star(client, engineer)
    fid = g["fact_orders"]["id"]
    client.patch(f"/api/v1/datasets/{g['dim_customers']['id']}", headers=as_admin, json={"allowed_roles": ["data_engineer"]})
    r = client.post(f"/api/v1/explore/{fid}/query", headers=analyst, json={"dimensions": [{"field": "customer.city"}], "measures": [{"field": "total"}]})
    assert r.status_code == 422 and "dim_customers" in r.text  # the join is checked like any SQL Studio query
    ok = q(client, analyst, fid, {"measures": [{"field": "total"}]})
    assert ok["rows"] == [[4240]]
    res = q(client, engineer, fid, {"dimensions": [{"field": "customer.city"}], "measures": [{"field": "total"}]})
    d = client.post("/api/v1/dashboards", headers=engineer, json={"title": "Explorer"}).json()
    w = {"title": "Total by city", "type": "bar_horizontal", "source": {"sql": res["sql"]}, "x": res["dimensions"][0], "y": res["measures"],
         "options": {"explore": {"dataset_id": fid}}}
    r = client.post(f"/api/v1/dashboards/{d['id']}/widgets", headers=engineer, json=w)
    assert r.status_code == 200, r.text
    data = client.post(f"/api/v1/dashboards/{d['id']}/data", headers=engineer, json={}).json()
    assert next(iter(data["widgets"].values()))["rows"][0] == ["Paris", 1970]


def test_gold_analysis_can_be_limited_to_one_domain(client, engineer):
    shop(client, engineer)  # six Silver tables of the shop
    other = bronze(client, engineer, "raw_people", "customer_id,customer_name\n1,Alien\n2,Other\n")  # same key values, other business
    d_shop = client.post("/api/v1/domains", headers=engineer, json={"name": "Shop"}).json()
    d_other = client.post("/api/v1/domains", headers=engineer, json={"name": "People"}).json()
    cat = catalog(client, engineer)
    shop_ids = [v["id"] for k, v in cat.items() if k.startswith("silver.")]
    client.post("/api/v1/domains/assign", headers=engineer, json={"dataset_ids": shop_ids, "domain_id": d_shop["id"]})
    client.post("/api/v1/domains/assign", headers=engineer, json={"dataset_ids": [other["id"]], "domain_id": d_other["id"]})
    scoped = client.get(f"/api/v1/gold-models/analysis?domain_id={d_shop['id']}", headers=engineer).json()
    assert {t["name"] for t in scoped["silver_tables"]} == {"customers", "categories", "products", "orders", "order_items", "payments"}
    assert client.get(f"/api/v1/gold-models/analysis?domain_id={d_other['id']}", headers=engineer).json()["silver_tables"] == []
    model = scoped["models"][0]
    r = client.post("/api/v1/gold-models/preview", headers=engineer, json={"model_id": model["id"], "domain_id": d_shop["id"]})
    assert r.status_code == 200, r.text  # the model id is found again in the same scoped analysis
