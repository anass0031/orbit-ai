"""Week 6 — ML: experiments on recorded dataset versions, metrics vs naive baselines, reproducibility, artifacts, registry."""
import pandas as pd

from app.models import Experiment
from app.services.ml import load_model

REG = dict(task="regression", model_type="random_forest_regressor", target="amount",
           features=["quantity", "unit_price", "segment", "region", "category"], params={"n_estimators": 60},
           split={"strategy": "random", "test_size": 0.25, "random_state": 7})


def train(client, h, **body):
    r = client.post("/api/v1/ml/experiments", headers=h, json=body)
    assert r.status_code == 202, r.text
    return client.get(f"/api/v1/ml/experiments/{r.json()['id']}", headers=h).json()


def test_permissions_and_catalog(client, engineer, analyst, sales):
    b = sales["silver"]
    assert client.get("/api/v1/ml/catalog", headers=engineer).status_code == 200  # engineers read results
    assert client.post("/api/v1/ml/experiments", headers=engineer, json={**REG, "dataset_id": b["id"]}).status_code == 403
    d = next(x for x in client.get("/api/v1/ml/datasets", headers=analyst).json() if x["id"] == b["id"])
    assert d["eligible"] and not any(c["name"].startswith("_") for c in d["columns"])  # technical columns are not features


def test_validation(client, analyst, sales):
    def bad(**over):
        r = client.post("/api/v1/ml/experiments", headers=analyst, json={**REG, "dataset_id": sales["silver"]["id"], **over})
        assert r.status_code == 422, r.text
        return r.json()["error"]

    assert "numeric target" in bad(target="segment")["message"]
    assert "classification model" in bad(model_type="logistic_regression")["message"]
    assert "leak" in bad(features=["quantity", "amount"])["message"]
    assert bad(features=["nope"])["details"][0]["field"] == "features"
    assert bad(params={"n_estimators": 5})["details"][0]["field"] == "params.n_estimators"
    assert bad(params={"bogus": 1})["details"][0]["field"] == "params"
    assert bad(split={"test_size": 0.9})["details"][0]["field"] == "split.test_size"
    assert bad(split={"strategy": "time", "time_column": "region"})["details"][0]["field"] == "split.time_column"
    assert bad(dataset_version=99)["details"][0]["field"] == "version"


def test_regression_beats_the_baseline_and_is_reproducible(client, analyst, sales, db):
    b = sales["silver"]
    e = train(client, analyst, name="Amount RF", dataset_id=b["id"], **REG)
    assert e["status"] == "succeeded", e["logs"][-4:]
    m = e["metrics"]
    # amount = quantity × price × segment factor: the model must clearly beat "predict the training mean"
    assert m["r2"] > 0.8 and m["mae"] < 0.5 * m["baseline_mae"] and m["baseline"] == "always predict the training mean"
    assert m["train_rows"] + m["test_rows"] == b["row_count"]
    assert e["dataset_version"] == b["current_version"] and e["artifact_location"].endswith("model.joblib")
    imp = {f["feature"]: f["importance"] for f in e["feature_importance"]}
    assert set(imp) == set(REG["features"]) and abs(sum(imp.values()) - 1) < 0.01
    assert min(imp, key=imp.get) == "region"  # the amount does not depend on the region

    again = client.post(f"/api/v1/ml/experiments/{e['id']}/rerun", headers=analyst).json()
    assert again["status"] == "succeeded" and again["dataset_version"] == e["dataset_version"]
    assert {k: v for k, v in again["metrics"].items() if k != "fit_seconds"} == {k: v for k, v in m.items() if k != "fit_seconds"}

    bundle = load_model(db.get(Experiment, e["id"]))
    sample = pd.DataFrame([{"quantity": 2.0, "unit_price": 300.0, "segment": "Enterprise", "region": "Europe", "category": "Services"}])
    assert bundle["target"] == "amount" and abs(float(bundle["pipeline"].predict(sample)[0]) - 600) < 150


def test_classification_metrics_and_time_split(client, analyst, sales):
    b = sales["silver"]
    e = train(client, analyst, name="Segment", dataset_id=b["id"], task="classification", model_type="gradient_boosting_classifier",
              target="segment", features=["amount", "quantity", "unit_price", "order_date"], params={"n_estimators": 50},
              split={"strategy": "time", "time_column": "order_date", "test_size": 0.2})
    assert e["status"] == "succeeded", e["logs"][-4:]
    m = e["metrics"]
    assert m["accuracy"] > m["baseline_accuracy"] and "most frequent class" in m["baseline"]
    cm = m["confusion_matrix"]
    assert cm["labels"] == ["Enterprise", "Mid-Market", "SMB"] and sum(map(sum, cm["matrix"])) == m["test_rows"]
    assert {"roc_auc", "f1_macro", "per_class", "baseline_f1_macro"} <= set(m)
    # date features are expanded for training but reported under their own column name
    assert {f["feature"] for f in e["feature_importance"]} == {"amount", "quantity", "unit_price", "order_date"}
    assert any("Time split" in line["msg"] for line in e["logs"]) and any("expanded to year" in line["msg"] for line in e["logs"])

    single = train(client, analyst, dataset_id=b["id"], task="classification", model_type="logistic_regression",
                   target="order_id", features=["amount"])
    assert single["status"] == "failed" and "classes" in single["error_message"]


def test_compare_and_registry(client, analyst, engineer, sales):
    b = sales["silver"]
    a = train(client, analyst, name="Ridge", dataset_id=b["id"], **{**REG, "model_type": "ridge_regression", "params": {"alpha": 1.0}})
    g = train(client, analyst, name="GBR", dataset_id=b["id"], **{**REG, "model_type": "gradient_boosting_regressor", "params": {"n_estimators": 80}})
    cmp = client.get(f"/api/v1/ml/experiments?ids={a['id']},{g['id']}", headers=engineer).json()
    assert {x["id"] for x in cmp} == {a["id"], g["id"]} and all("r2" in x["metrics"] and "baseline_r2" in x["metrics"] for x in cmp)

    assert client.post(f"/api/v1/ml/experiments/{a['id']}/register", headers=engineer, json={"name": "amount_model"}).status_code == 403
    assert client.post(f"/api/v1/ml/experiments/{a['id']}/register", headers=analyst, json={"name": "Bad Name"}).status_code == 422
    v1 = client.post(f"/api/v1/ml/experiments/{a['id']}/register", headers=analyst, json={"name": "amount_model"}).json()
    v2 = client.post(f"/api/v1/ml/experiments/{g['id']}/register", headers=analyst, json={"name": "amount_model", "description": "boosted"}).json()
    assert (v1["version"], v2["version"]) == (1, 2)
    assert client.post(f"/api/v1/ml/experiments/{a['id']}/register", headers=analyst, json={"name": "amount_model"}).status_code == 409
    clf = train(client, analyst, dataset_id=b["id"], task="classification", model_type="logistic_regression", target="segment",
                features=["amount", "quantity"])
    assert client.post(f"/api/v1/ml/experiments/{clf['id']}/register", headers=analyst, json={"name": "amount_model"}).status_code == 409

    assert client.post(f"/api/v1/ml/models/{v1['id']}/stage", headers=analyst, json={"stage": "staging"}).json()["stage"] == "staging"
    client.post(f"/api/v1/ml/models/{v1['id']}/stage", headers=analyst, json={"stage": "production"})
    client.post(f"/api/v1/ml/models/{v2['id']}/stage", headers=analyst, json={"stage": "production"})
    assert client.post(f"/api/v1/ml/models/{v2['id']}/stage", headers=analyst, json={"stage": "nope"}).status_code == 422
    model = next(m for m in client.get("/api/v1/ml/models", headers=engineer).json() if m["name"] == "amount_model")
    assert {v["version"]: v["stage"] for v in model["versions"]} == {1: "archived", 2: "production"}  # one production version
    assert model["versions"][0]["dataset"] == b["qualified_name"] and model["versions"][0]["dataset_version"]
    s = client.get("/api/v1/ml/summary", headers=analyst).json()
    assert s["models"] == 1 and s["production"] == 1
