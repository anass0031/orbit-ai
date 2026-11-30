"""A generated snowflake model is published to the PostgreSQL warehouse with its real foreign keys."""
import psycopg
import pytest

from app.core.config import get_settings
from app.lakehouse import catalog
from app.models import Dataset, Pipeline, PipelineRun
from app.services import warehouse
from tests.test_gold_models import analysis, generate, shop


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


def test_snowflake_model_is_published_with_parent_dimensions_first(client, engineer, db, wh):
    shop(client, engineer)
    snow = next(m for m in analysis(client, engineer)["models"] if m["schema_type"] == "snowflake")
    out = generate(client, engineer, snow["id"])
    run = db.get(PipelineRun, out["run"]["id"])
    gold = [d for d in db.query(Dataset).filter(Dataset.layer == "gold").all()]
    written = sorted(((d, catalog.get_version(db, d, None)) for d in gold), key=lambda x: x[0].name, reverse=True)  # dim_products comes before dim_categories
    report = warehouse.publish(db, run, db.get(Pipeline, run.pipeline_id), written)
    assert "totals match Gold" in report["message"]
    assert wh.execute("SELECT count(*) FROM warehouse.fact_order_items").fetchone()[0] == 6
    parents = wh.execute("""SELECT ref.relname FROM pg_constraint c JOIN pg_class t ON c.conrelid = t.oid JOIN pg_class ref ON c.confrelid = ref.oid
                            WHERE c.contype = 'f' AND t.relname = 'dim_products'""").fetchall()
    assert parents == [("dim_categories",)]
    names = wh.execute("""SELECT c.category_name, sum(f.quantity) FROM warehouse.fact_order_items f JOIN warehouse.dim_products p ON f.product_key = p.product_key
                          JOIN warehouse.dim_categories c ON p.category_key = c.category_key GROUP BY 1 ORDER BY 1""").fetchall()
    assert names == [("Laptops", 2), ("Phones", 4)]
