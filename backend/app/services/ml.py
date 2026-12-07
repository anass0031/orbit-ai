"""Machine learning: experiments (scikit-learn), metrics vs a naive baseline, feature importance, model registry.

Reproducibility: an experiment records the exact dataset *version*, target, features, split and parameters
(including `random_state`). Re-running it trains on the same immutable Parquet version with the same seed, so the
metrics are identical. The fitted pipeline (preprocessing + model) is stored with joblib in the lakehouse bucket.

Baselines (the "naive prediction" of the cahier des charges):
- classification: always predict the most frequent class of the training set;
- regression:     always predict the mean of the training target.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import time
from datetime import UTC, datetime

import joblib
import numpy as np
import pandas as pd
import sklearn
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.permissions import can_read_dataset
from app.db.base import new_id, utcnow
from app.db.session import SessionLocal
from app.lakehouse import catalog
from app.lakehouse.storage import get_storage
from app.models import MODEL_STAGES, Dataset, Experiment, ModelVersion, User
from app.services.audit import audit
from app.services.runs import Cancelled, RunTracker

TASKS = ("classification", "regression")
MIN_ROWS = 20
MAX_CLASSES = 50
MAX_TRAIN_ROWS = 500_000
META_PREFIXES = ("_", "kafka_")  # technical columns added by ingestion: never used as features
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,79}$")

# model_type → (task, label, {param: (kind, default, min, max)})
MODELS: dict[str, tuple[str, str, dict]] = {
    "logistic_regression": ("classification", "Logistic regression", {"C": ("float", 1.0, 0.001, 100.0), "max_iter": ("int", 500, 50, 5000)}),
    "random_forest_classifier": ("classification", "Random forest", {"n_estimators": ("int", 200, 10, 1000), "max_depth": ("int?", None, 1, 50),
                                                                    "min_samples_leaf": ("int", 1, 1, 100)}),
    "gradient_boosting_classifier": ("classification", "Gradient boosting", {"n_estimators": ("int", 150, 10, 1000),
                                                                             "learning_rate": ("float", 0.1, 0.001, 1.0), "max_depth": ("int", 3, 1, 12)}),
    "ridge_regression": ("regression", "Ridge (linear) regression", {"alpha": ("float", 1.0, 0.0, 1000.0)}),
    "random_forest_regressor": ("regression", "Random forest", {"n_estimators": ("int", 200, 10, 1000), "max_depth": ("int?", None, 1, 50),
                                                                "min_samples_leaf": ("int", 1, 1, 100)}),
    "gradient_boosting_regressor": ("regression", "Gradient boosting", {"n_estimators": ("int", 150, 10, 1000),
                                                                        "learning_rate": ("float", 0.1, 0.001, 1.0), "max_depth": ("int", 3, 1, 12)}),
}


def model_catalog() -> dict:
    return {"tasks": list(TASKS), "models": [
        {"type": k, "task": t, "label": lbl, "params": [{"name": n, "kind": kind, "default": d, "min": lo, "max": hi}
                                                       for n, (kind, d, lo, hi) in p.items()]}
        for k, (t, lbl, p) in MODELS.items()]}


# ── dataset eligibility ───────────────────────────────────────────────────
def usable_columns(schema: list[dict]) -> list[dict]:
    return [c for c in (schema or []) if not c["name"].startswith(META_PREFIXES)]


def eligible_datasets(db: Session, user: User) -> list[dict]:
    out = []
    for d in db.scalars(select(Dataset).where(Dataset.current_version > 0).order_by(Dataset.layer.desc(), Dataset.name)):
        if not can_read_dataset(user.role, d):
            continue
        cols = usable_columns(d.schema)
        reasons = []
        if (d.row_count or 0) < MIN_ROWS:
            reasons.append(f"needs at least {MIN_ROWS} rows")
        if len(cols) < 2:
            reasons.append("needs a target and at least one feature column")
        out.append({"id": d.id, "qualified_name": d.qualified_name, "layer": d.layer, "rows": d.row_count, "columns": cols,
                    "current_version": d.current_version, "versions": list(range(d.current_version, 0, -1))[:20],
                    "quality_score": d.quality_score, "eligible": not reasons, "reasons": reasons})
    return out


# ── validation & creation ─────────────────────────────────────────────────
def _params(model_type: str, given: dict) -> dict:
    spec = MODELS[model_type][2]
    unknown = sorted(set(given) - set(spec))
    if unknown:
        raise ValidationFailed(f"Unknown parameter(s) for {model_type}: {', '.join(unknown)}",
                               details=[{"field": "params", "message": f"unknown: {', '.join(unknown)}"}])
    out, errors = {}, []
    for name, (kind, default, lo, hi) in spec.items():
        v = given.get(name, default)
        if v is None or v == "":
            if kind.endswith("?"):
                out[name] = None
                continue
            v = default
        try:
            v = int(v) if kind.startswith("int") else float(v)
            if isinstance(v, float) and not math.isfinite(v):
                raise ValueError
        except (TypeError, ValueError):
            errors.append({"field": f"params.{name}", "message": f"{name} must be a number"})
            continue
        if not lo <= v <= hi:
            errors.append({"field": f"params.{name}", "message": f"{name} must be between {lo} and {hi}"})
        out[name] = v
    if errors:
        raise ValidationFailed("Invalid model parameters", details=errors)
    return out


def _split(task: str, split: dict, cols: dict[str, dict]) -> dict:
    strategy = split.get("strategy", "random")
    if strategy not in ("random", "time"):
        raise ValidationFailed("The split strategy must be 'random' or 'time'", details=[{"field": "split.strategy", "message": "random | time"}])
    try:
        test_size = float(split.get("test_size", 0.2))
    except (TypeError, ValueError):
        test_size = -1
    if not 0.1 <= test_size <= 0.5:
        raise ValidationFailed("The test size must be between 0.1 and 0.5", details=[{"field": "split.test_size", "message": "0.1–0.5"}])
    out = {"strategy": strategy, "test_size": test_size, "random_state": int(split.get("random_state", 42))}
    folds = int(split.get("cv_folds") or 0)
    if folds and not 3 <= folds <= 10:
        raise ValidationFailed("Cross-validation needs 3 to 10 folds (0 = off)", details=[{"field": "split.cv_folds", "message": "0 or 3–10"}])
    if folds:
        out["cv_folds"] = folds
    if strategy == "time":
        tc = split.get("time_column")
        if tc not in cols or cols[tc]["type"] not in ("timestamp", "date"):
            raise ValidationFailed("A time split needs a date or timestamp column",
                                   details=[{"field": "split.time_column", "message": "choose a date / timestamp column"}])
        out["time_column"] = tc
    elif task == "classification":
        out["stratify"] = bool(split.get("stratify", True))
    return out


def create_experiment(db: Session, user: User, *, name: str | None, dataset_id: str, version: int | None, task: str,
                      model_type: str, target: str, features: list[str] | None, split: dict, params: dict) -> Experiment:
    ds = db.get(Dataset, dataset_id)
    if ds is None or not can_read_dataset(user.role, ds):
        raise ValidationFailed("Dataset not found or not readable by your role", details=[{"field": "dataset_id", "message": "unknown dataset"}])
    try:
        dv = catalog.get_version(db, ds, version)
    except NotFound as exc:
        raise ValidationFailed(f"{ds.qualified_name} has no version {version}", details=[{"field": "version", "message": "unknown version"}]) from exc
    if task not in TASKS:
        raise ValidationFailed("The task must be classification or regression", details=[{"field": "task", "message": "invalid task"}])
    if model_type not in MODELS:
        raise ValidationFailed(f"Unknown model type '{model_type}'", details=[{"field": "model_type", "message": "unknown model"}])
    if MODELS[model_type][0] != task:
        raise ValidationFailed(f"{MODELS[model_type][1]} ({model_type}) is a {MODELS[model_type][0]} model",
                               details=[{"field": "model_type", "message": f"not a {task} model"}])
    cols = {c["name"]: c for c in usable_columns(dv.schema)}
    if target not in cols:
        raise ValidationFailed(f"Target '{target}' is not a column of {ds.qualified_name} v{dv.version}",
                               details=[{"field": "target", "message": "unknown column"}])
    if task == "regression" and cols[target]["type"] not in ("integer", "double"):
        raise ValidationFailed(f"Regression needs a numeric target; '{target}' is {cols[target]['type']} — use classification",
                               details=[{"field": "target", "message": "not numeric"}])
    feats = list(features or [c for c in cols if c != target])
    bad = [f for f in feats if f not in cols]
    if bad:
        raise ValidationFailed(f"Unknown feature column(s): {', '.join(bad)}", details=[{"field": "features", "message": "unknown column"}])
    if target in feats:
        raise ValidationFailed("The target cannot also be a feature (that would leak the answer)",
                               details=[{"field": "features", "message": "contains the target"}])
    if not feats:
        raise ValidationFailed("Choose at least one feature", details=[{"field": "features", "message": "required"}])
    sp = _split(task, split or {}, cols)
    name = (name or "").strip() or f"{MODELS[model_type][1]} → {target}"
    e = Experiment(name=name[:160], task=task, model_type=model_type, dataset_id=ds.id, dataset_version=dv.version, target=target,
                   features=feats, split=sp, params=_params(model_type, params or {}), status="queued", triggered_by_id=user.id,
                   logs=[{"ts": utcnow().isoformat(timespec="seconds"), "level": "info", "msg": "Experiment queued"}])
    db.add(e)
    db.flush()
    audit(db, actor=user, action="ml.experiment_create", resource_type="experiment", resource_id=e.id,
          details={"dataset": f"{ds.qualified_name} v{dv.version}", "model_type": model_type, "target": target})
    return e


def rerun(db: Session, user: User, e: Experiment) -> Experiment:
    """Same dataset version, features, split, parameters and seed → same metrics."""
    return create_experiment(db, user, name=f"{e.name} (re-run)", dataset_id=e.dataset_id, version=e.dataset_version, task=e.task,
                             model_type=e.model_type, target=e.target, features=list(e.features), split=dict(e.split), params=dict(e.params))


def get_experiment(db: Session, exp_id: str) -> Experiment:
    e = db.get(Experiment, exp_id)
    if e is None:
        raise NotFound("Experiment not found")
    return e


def start(db: Session, e: Experiment) -> Experiment:
    from app.core.errors import ServiceUnavailable
    from app.worker.dispatch import dispatch

    db.commit()
    try:
        dispatch("experiment", e.id)
    except ServiceUnavailable as exc:
        e.status, e.finished_at, e.error_class, e.error_message = "failed", utcnow(), "queue_unavailable", exc.message
        db.commit()
        raise
    db.refresh(e)
    return e


# ── training (Celery worker) ──────────────────────────────────────────────
def _build(model_type: str, params: dict, X: pd.DataFrame, random_state: int):
    from sklearn.compose import ColumnTransformer
    from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor, RandomForestClassifier, RandomForestRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    numeric = [c for c in X.columns if pd.api.types.is_numeric_dtype(X[c]) and not pd.api.types.is_bool_dtype(X[c])]
    categorical = [c for c in X.columns if c not in numeric]
    num_steps = [("impute", SimpleImputer(strategy="median"))]
    if model_type in ("logistic_regression", "ridge_regression"):
        num_steps.append(("scale", StandardScaler()))
    pre = ColumnTransformer([
        ("num", Pipeline(num_steps), numeric),
        ("cat", Pipeline([("impute", SimpleImputer(strategy="most_frequent")),
                          ("onehot", OneHotEncoder(handle_unknown="infrequent_if_exist", max_categories=30))]), categorical),
    ], verbose_feature_names_out=False)
    p = dict(params)
    model = {
        "logistic_regression": lambda: LogisticRegression(C=p["C"], max_iter=p["max_iter"]),
        "random_forest_classifier": lambda: RandomForestClassifier(random_state=random_state, n_jobs=-1, **p),
        "gradient_boosting_classifier": lambda: GradientBoostingClassifier(random_state=random_state, **p),
        "ridge_regression": lambda: Ridge(alpha=p["alpha"]),
        "random_forest_regressor": lambda: RandomForestRegressor(random_state=random_state, n_jobs=-1, **p),
        "gradient_boosting_regressor": lambda: GradientBoostingRegressor(random_state=random_state, **p),
    }[model_type]()
    return Pipeline([("prep", pre), ("model", model)]), numeric, categorical


def _prepare(df: pd.DataFrame, features: list[str]) -> tuple[pd.DataFrame, list[str]]:
    """Dates / timestamps → numeric parts; booleans / text → categories for one-hot encoding. Returns X and notes."""
    X = pd.DataFrame(index=df.index)
    notes = []
    for f in features:
        s = df[f]
        if pd.api.types.is_datetime64_any_dtype(s) or (s.dtype == object and s.notna().any()
                                                       and s.dropna().map(lambda v: hasattr(v, "year")).all()):
            s = pd.to_datetime(s, errors="coerce", utc=True)
            X[f"{f}__year"], X[f"{f}__month"], X[f"{f}__dayofweek"] = s.dt.year, s.dt.month, s.dt.dayofweek
            notes.append(f"'{f}' expanded to year, month and day of week")
        elif pd.api.types.is_bool_dtype(s):
            X[f] = s.astype("string").astype(object)
        elif pd.api.types.is_numeric_dtype(s):
            X[f] = s.astype(float)
        else:
            X[f] = s.astype(object).where(s.notna(), None)
            if s.nunique(dropna=True) > 0.5 * max(1, len(s)) and len(s) > 50:
                notes.append(f"'{f}' looks like an identifier ({s.nunique()} distinct values); only the 30 most frequent are encoded")
    return X, notes


def _importance(pipe, features: list[str]) -> list[dict]:
    """Importance per original column (one-hot categories and date parts summed back), normalised to 1."""
    model = pipe.named_steps["model"]
    names = list(pipe.named_steps["prep"].get_feature_names_out())
    if hasattr(model, "feature_importances_"):
        raw = np.asarray(model.feature_importances_, dtype=float)
    elif hasattr(model, "coef_"):
        coef = np.asarray(model.coef_, dtype=float)
        raw = np.abs(coef).mean(axis=0) if coef.ndim == 2 else np.abs(coef)
    else:
        return []
    agg: dict[str, float] = {}
    for n, v in zip(names, raw, strict=False):
        base = next((f for f in sorted(features, key=len, reverse=True) if n == f or n.startswith(f"{f}_")), n)
        agg[base] = agg.get(base, 0.0) + float(v)
    total = sum(agg.values()) or 1.0
    return sorted(({"feature": k, "importance": round(v / total, 4)} for k, v in agg.items()), key=lambda r: -r["importance"])


def _metrics_classification(y_test, pred, proba, labels, y_train) -> dict:
    from sklearn import metrics as m

    out = {
        "accuracy": m.accuracy_score(y_test, pred),
        "balanced_accuracy": m.balanced_accuracy_score(y_test, pred),
        "precision_macro": m.precision_score(y_test, pred, average="macro", zero_division=0),
        "recall_macro": m.recall_score(y_test, pred, average="macro", zero_division=0),
        "f1_macro": m.f1_score(y_test, pred, average="macro", zero_division=0),
        "f1_weighted": m.f1_score(y_test, pred, average="weighted", zero_division=0),
    }
    if proba is not None and len(labels) >= 2 and len(set(y_test)) >= 2:
        try:
            out["roc_auc"] = (m.roc_auc_score(y_test, proba[:, 1]) if len(labels) == 2
                              else m.roc_auc_score(y_test, proba, multi_class="ovr", labels=labels))
        except ValueError:
            pass
    majority = pd.Series(y_train).value_counts().idxmax()
    out["baseline_accuracy"] = m.accuracy_score(y_test, [majority] * len(y_test))
    out["baseline_f1_macro"] = m.f1_score(y_test, [majority] * len(y_test), average="macro", zero_division=0)
    out = {k: round(float(v), 4) for k, v in out.items()}
    out["confusion_matrix"] = {"labels": [str(x) for x in labels], "matrix": m.confusion_matrix(y_test, pred, labels=labels).tolist()}
    out["per_class"] = [{"label": str(lbl), "precision": round(float(p), 4), "recall": round(float(r), 4), "f1": round(float(f), 4),
                         "support": int(s)}
                        for lbl, p, r, f, s in zip(labels, *m.precision_recall_fscore_support(y_test, pred, labels=labels, zero_division=0), strict=False)]
    out["baseline"] = f"always predict '{majority}' (most frequent class)"
    return out


def _metrics_regression(y_test, pred, y_train) -> dict:
    from sklearn import metrics as m

    y_test = np.asarray(y_test, dtype=float)
    base = np.full_like(y_test, float(np.mean(y_train)))
    out = {"mae": m.mean_absolute_error(y_test, pred), "rmse": math.sqrt(m.mean_squared_error(y_test, pred)),
           "r2": m.r2_score(y_test, pred), "baseline_mae": m.mean_absolute_error(y_test, base),
           "baseline_rmse": math.sqrt(m.mean_squared_error(y_test, base)), "baseline_r2": m.r2_score(y_test, base)}
    if np.all(np.abs(y_test) > 1e-9):
        out["mape"] = m.mean_absolute_percentage_error(y_test, pred)
    out = {k: round(float(v), 4) for k, v in out.items()}
    out["baseline"] = "always predict the training mean"
    idx = np.linspace(0, len(y_test) - 1, num=min(200, len(y_test)), dtype=int)
    out["sample_predictions"] = [{"actual": round(float(y_test[i]), 4), "predicted": round(float(pred[i]), 4)} for i in idx]
    return out


def execute_experiment(exp_id: str) -> None:
    from sklearn.model_selection import train_test_split

    with SessionLocal() as db:
        e = db.get(Experiment, exp_id)
        if e is None or e.status != "queued":
            return
        t = RunTracker(db, e, "experiment")
        try:
            t.start()
            ds = db.get(Dataset, e.dataset_id)
            cols = list(dict.fromkeys([*e.features, e.target] + ([e.split["time_column"]] if e.split.get("time_column") else [])))
            table = catalog.read_table(catalog.get_version(db, ds, e.dataset_version), MAX_TRAIN_ROWS).select(cols)
            df = table.to_pandas(timestamp_as_object=False)
            t.log(f"Loaded {ds.qualified_name} v{e.dataset_version}: {len(df):,} rows, {len(e.features)} feature(s), target '{e.target}'")
            n0 = len(df)
            df = df[df[e.target].notna()]
            if len(df) < n0:
                t.log(f"Dropped {n0 - len(df):,} row(s) with an empty target", level="warning")
            if len(df) < MIN_ROWS:
                raise ValidationFailed(f"Only {len(df)} usable row(s); at least {MIN_ROWS} are needed")
            y = df[e.target]
            if e.task == "classification":
                y = y.astype(str)
                counts = y.value_counts()
                if len(counts) < 2:
                    raise ValidationFailed(f"Target '{e.target}' has a single class ({counts.index[0]}); nothing to learn")
                if len(counts) > MAX_CLASSES:
                    raise ValidationFailed(f"Target '{e.target}' has {len(counts)} classes (max {MAX_CLASSES}); is it an identifier? "
                                           "Try regression or another target")
                rare = counts[counts < 2]
                if len(rare):
                    t.log(f"Classes with fewer than 2 rows cannot be split reliably: {', '.join(rare.index[:5])}", level="warning")
            X, notes = _prepare(df, e.features)
            for n in notes:
                t.log(n)
            t.check_cancel()
            rs = int(e.split.get("random_state", 42))
            if e.split["strategy"] == "time":
                order = pd.to_datetime(df[e.split["time_column"]], errors="coerce", utc=True).sort_values(kind="stable").index
                cut = int(len(order) * (1 - e.split["test_size"]))
                tr, te = order[:cut], order[cut:]
                X_train, X_test, y_train, y_test = X.loc[tr], X.loc[te], y.loc[tr], y.loc[te]
                t.log(f"Time split on {e.split['time_column']}: train = oldest {len(tr):,}, test = newest {len(te):,}")
            else:
                strat = y if e.task == "classification" and e.split.get("stratify") and y.value_counts().min() >= 2 else None
                X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=e.split["test_size"], random_state=rs, stratify=strat)
                t.log(f"Random split (seed {rs}{', stratified' if strat is not None else ''}): {len(X_train):,} train / {len(X_test):,} test")
            pipe, numeric, categorical = _build(e.model_type, e.params, X_train, rs)
            t0 = time.perf_counter()
            pipe.fit(X_train, y_train)
            fit_s = time.perf_counter() - t0
            t.log(f"Trained {MODELS[e.model_type][1]} in {fit_s:.2f} s ({len(numeric)} numeric, {len(categorical)} categorical input(s))")
            t.check_cancel()
            pred = pipe.predict(X_test)
            if e.task == "classification":
                labels = sorted(y.unique().tolist())
                proba = pipe.predict_proba(X_test) if hasattr(pipe, "predict_proba") else None
                if proba is not None:
                    order = list(pipe.classes_)
                    proba = proba[:, [order.index(lbl) for lbl in labels]] if set(labels) <= set(order) else None
                metrics = _metrics_classification(y_test, pred, proba, labels, y_train)
                headline = f"accuracy {metrics['accuracy']:.3f} (baseline {metrics['baseline_accuracy']:.3f}), macro F1 {metrics['f1_macro']:.3f}"
            else:
                metrics = _metrics_regression(y_test, pred, y_train)
                headline = f"R² {metrics['r2']:.3f}, MAE {metrics['mae']:,.2f} (baseline MAE {metrics['baseline_mae']:,.2f})"
            metrics.update({"train_rows": int(len(X_train)), "test_rows": int(len(X_test)), "fit_seconds": round(fit_s, 3)})
            if e.split.get("cv_folds"):  # k-fold cross-validation on the training rows: is the test score stable?
                from sklearn.base import clone
                from sklearn.model_selection import KFold, StratifiedKFold, cross_val_score

                k = int(e.split["cv_folds"])
                if e.task == "classification" and y_train.value_counts().min() >= k:
                    folds, scoring = StratifiedKFold(k, shuffle=True, random_state=rs), "f1_macro"
                else:
                    folds, scoring = KFold(k, shuffle=True, random_state=rs), "f1_macro" if e.task == "classification" else "r2"
                scores = cross_val_score(clone(pipe), X_train, y_train, cv=folds, scoring=scoring)
                metrics.update({"cv_folds": k, "cv_metric": scoring, "cv_mean": round(float(scores.mean()), 4),
                                "cv_std": round(float(scores.std()), 4), "cv_scores": [round(float(x), 4) for x in scores]})
                t.log(f"{k}-fold cross-validation ({scoring}): {scores.mean():.3f} ± {scores.std():.3f}")
            e.metrics = metrics
            e.feature_importance = _importance(pipe, list(e.features))
            t.log(f"Test metrics: {headline}")

            buf = io.BytesIO()
            joblib.dump({"pipeline": pipe, "experiment_id": e.id, "features": e.features, "target": e.target, "task": e.task,
                         "sklearn": sklearn.__version__, "trained_at": datetime.now(UTC).isoformat()}, buf, compress=3)
            data = buf.getvalue()
            digest = hashlib.sha256(data).hexdigest()
            key = f"models/experiments/{e.id}/model.joblib"
            get_storage().put_bytes(key, data)
            get_storage().put_bytes(key.replace("model.joblib", "meta.json"), json.dumps({
                "experiment_id": e.id, "dataset": ds.qualified_name, "dataset_version": e.dataset_version, "target": e.target,
                "features": e.features, "split": e.split, "params": e.params, "model_type": e.model_type,
                "metrics": {k: v for k, v in metrics.items() if not isinstance(v, list | dict)}, "sha256": digest,
                "sklearn": sklearn.__version__}, indent=2).encode(), "application/json")
            e.artifact_location = key
            t.log(f"Model stored: {key} ({len(data):,} bytes, sha256 {digest[:12]}…)")
            t.succeed(records_in=n0, records_out=int(len(X_test)))
            db.commit()
        except Cancelled:
            t.cancelled()
            db.commit()
        except Exception as exc:  # noqa: BLE001 - recorded on the experiment
            t.fail(exc)
            db.commit()


def load_model(e: Experiment) -> dict:
    if not e.artifact_location:
        raise ValidationFailed("This experiment has no stored model")
    return joblib.load(io.BytesIO(get_storage().get_bytes(e.artifact_location)))


# ── outputs ───────────────────────────────────────────────────────────────
def experiment_out(db: Session, e: Experiment, *, detail: bool = False) -> dict:
    ds = db.get(Dataset, e.dataset_id)
    out = {
        "id": e.id, "name": e.name, "task": e.task, "model_type": e.model_type, "model_label": MODELS.get(e.model_type, ("", e.model_type))[1],
        "dataset_id": e.dataset_id, "dataset": ds.qualified_name if ds else "(deleted)", "dataset_version": e.dataset_version,
        "target": e.target, "features": e.features, "split": e.split, "params": e.params, "status": e.status,
        "metrics": e.metrics or {}, "feature_importance": e.feature_importance or [], "artifact_location": e.artifact_location,
        "queued_at": e.queued_at, "started_at": e.started_at, "finished_at": e.finished_at, "duration_ms": e.duration_ms,
        "error_message": e.error_message, "attempt": e.attempt, "triggered_by_id": e.triggered_by_id,
        "registered": [{"name": m.name, "version": m.version, "stage": m.stage}
                       for m in db.scalars(select(ModelVersion).where(ModelVersion.experiment_id == e.id))],
    }
    if detail:
        out["logs"] = e.logs or []
    return out


def list_experiments(db: Session, ids: list[str] | None = None) -> list[dict]:
    q = select(Experiment)
    if ids:
        q = q.where(Experiment.id.in_(ids))
    return [experiment_out(db, e) for e in db.scalars(q.order_by(Experiment.queued_at.desc()).limit(200))]


# ── registry ──────────────────────────────────────────────────────────────
def register(db: Session, user: User, e: Experiment, *, name: str, description: str | None) -> ModelVersion:
    if e.status != "succeeded" or not e.artifact_location:
        raise ValidationFailed("Only a successful experiment with a stored model can be registered")
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise ValidationFailed("Model name: lowercase letters, digits, '_' or '-', starting with a letter",
                               details=[{"field": "name", "message": "e.g. order_amount_regressor"}])
    existing = db.scalars(select(ModelVersion).where(ModelVersion.name == name)).all()
    if existing:
        first = db.get(Experiment, existing[0].experiment_id)
        if first and first.task != e.task:
            raise Conflict(f"Model '{name}' holds {first.task} versions; use another name")
    if any(m.experiment_id == e.id for m in existing):
        raise Conflict(f"This experiment is already registered as {name}")
    mv = ModelVersion(experiment_id=e.id, name=name, version=max((m.version for m in existing), default=0) + 1, stage="registered",
                      artifact_location=e.artifact_location,
                      metrics={k: v for k, v in (e.metrics or {}).items() if not isinstance(v, list | dict)},
                      description=description, created_by_id=user.id)
    db.add(mv)
    db.flush()
    audit(db, actor=user, action="ml.model_register", resource_type="model_version", resource_id=mv.id,
          details={"name": name, "version": mv.version, "experiment": e.id})
    return mv


def set_stage(db: Session, user: User, mv: ModelVersion, stage: str) -> ModelVersion:
    if stage not in MODEL_STAGES:
        raise ValidationFailed(f"The stage must be one of {', '.join(MODEL_STAGES)}")
    previous = mv.stage
    if stage == "production":  # one production version per model: the previous one is archived
        for other in db.scalars(select(ModelVersion).where(ModelVersion.name == mv.name, ModelVersion.stage == "production",
                                                           ModelVersion.id != mv.id)):
            other.stage = "archived"
    mv.stage = stage
    audit(db, actor=user, action="ml.model_stage", resource_type="model_version", resource_id=mv.id,
          details={"name": mv.name, "version": mv.version, "from": previous, "to": stage})
    return mv


def models_out(db: Session) -> list[dict]:
    rows = db.scalars(select(ModelVersion).order_by(ModelVersion.name, ModelVersion.version.desc())).all()
    ids = {r.created_by_id for r in rows if r.created_by_id}
    users = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}
    out: dict[str, dict] = {}
    for r in rows:
        e = db.get(Experiment, r.experiment_id)
        ds = db.get(Dataset, e.dataset_id) if e else None
        m = out.setdefault(r.name, {"name": r.name, "task": e.task if e else None, "versions": []})
        m["versions"].append({"id": r.id, "version": r.version, "stage": r.stage, "metrics": r.metrics, "description": r.description,
                              "experiment_id": r.experiment_id, "model_label": MODELS.get(e.model_type, ("", ""))[1] if e else None,
                              "dataset": ds.qualified_name if ds else None, "dataset_version": e.dataset_version if e else None,
                              "created_by": users.get(r.created_by_id), "created_at": r.created_at,
                              "artifact_location": r.artifact_location})
    return list(out.values())


def get_model_version(db: Session, mv_id: str) -> ModelVersion:
    mv = db.get(ModelVersion, mv_id)
    if mv is None:
        raise NotFound("Model version not found")
    return mv


def summary(db: Session) -> dict:
    base = select(func.count()).select_from(Experiment)
    return {"experiments": db.scalar(base) or 0,
            "running": db.scalar(base.where(Experiment.status.in_(("queued", "running")))) or 0,
            "succeeded": db.scalar(base.where(Experiment.status == "succeeded")) or 0,
            "models": db.scalar(select(func.count(func.distinct(ModelVersion.name)))) or 0,
            "production": db.scalar(select(func.count()).select_from(ModelVersion).where(ModelVersion.stage == "production")) or 0}


# ── analyst: predictions, batch scoring, AutoML ─────────────────────────
MAX_PREDICT_ROWS = 1000


def _bundle(mv: ModelVersion) -> dict:
    return joblib.load(io.BytesIO(get_storage().get_bytes(mv.artifact_location)))


def _predict_frame(bundle: dict, df: pd.DataFrame) -> tuple[list, list | None, list | None]:
    missing = [f for f in bundle["features"] if f not in df.columns]
    if missing:
        raise ValidationFailed(f"Missing feature(s): {', '.join(missing)}", details=[{"field": "rows", "message": f"missing {', '.join(missing)}"}])
    X, _ = _prepare(df[bundle["features"]], bundle["features"])
    pipe = bundle["pipeline"]
    pred = pipe.predict(X)
    if bundle.get("task") == "classification" and hasattr(pipe, "predict_proba"):
        proba = pipe.predict_proba(X)
        classes = [str(c) for c in pipe.classes_]
        return [str(x) for x in pred], [float(max(r)) for r in proba], [dict(zip(classes, map(float, r), strict=True)) for r in proba]
    return [float(x) for x in pred], None, None


def predict(db: Session, user: User, mv: ModelVersion, rows: list[dict]) -> dict:
    """What-if predictions for a few rows typed in by the analyst."""
    if not rows:
        raise ValidationFailed("Give at least one row", details=[{"field": "rows", "message": "empty"}])
    if len(rows) > MAX_PREDICT_ROWS:
        raise ValidationFailed(f"At most {MAX_PREDICT_ROWS} rows per request")
    bundle = _bundle(mv)
    df = pd.DataFrame(rows)
    for f in bundle["features"]:  # values typed in a form arrive as text: convert what looks numeric / like a date
        if f in df and df[f].dtype == object:
            num = pd.to_numeric(df[f], errors="coerce")
            if num.notna().sum() == df[f].notna().sum():
                df[f] = num
    pred, prob, probs = _predict_frame(bundle, df)
    return {"model": mv.name, "version": mv.version, "stage": mv.stage, "task": bundle.get("task"), "target": bundle.get("target"),
            "features": bundle["features"],
            "predictions": [{"prediction": p, **({"probability": round(prob[i], 4), "probabilities": {k: round(v, 4) for k, v in probs[i].items()}}
                                                  if prob else {})} for i, p in enumerate(pred)]}


def score_dataset(db: Session, user: User, mv: ModelVersion, *, dataset_id: str, version: int | None, output_name: str,
                  column: str = "prediction") -> dict:
    """Batch scoring: every row of a dataset version + the model's prediction → new Gold dataset version."""
    from app.ingestion.schema import arrow_type_name

    ds = db.get(Dataset, dataset_id)
    if ds is None or not can_read_dataset(user.role, ds):
        raise ValidationFailed("Dataset not found or not readable by your role", details=[{"field": "dataset_id", "message": "unknown dataset"}])
    catalog.validate_dataset_name(output_name)
    if not re.match(r"^[a-z][a-z0-9_]{0,60}$", column):
        raise ValidationFailed("Prediction column: lowercase letters, digits and _", details=[{"field": "column", "message": "invalid"}])
    dv = catalog.get_version(db, ds, version)
    table = catalog.read_table(dv)
    bundle = _bundle(mv)
    pred, prob, _ = _predict_frame(bundle, table.to_pandas())
    import pyarrow as pa

    table = table.append_column(column, pa.array(pred, pa.string() if bundle.get("task") == "classification" else pa.float64()))
    if prob:
        table = table.append_column(f"{column}_probability", pa.array(prob, pa.float64()))
    out, odv = catalog.write_version(db, layer="gold", name=output_name, table=table,
                                     schema=[{"name": f.name, "type": arrow_type_name(f.type), "nullable": f.nullable} for f in table.schema],
                                     user=user, description=f"{ds.qualified_name} v{dv.version} scored by {mv.name} v{mv.version}")
    audit(db, actor=user, action="ml.score", resource_type="model_version", resource_id=mv.id,
          details={"dataset": f"{ds.qualified_name} v{dv.version}", "output": f"{out.qualified_name} v{odv.version}", "rows": table.num_rows})
    return {"dataset_id": out.id, "qualified_name": out.qualified_name, "version": odv.version, "rows": table.num_rows}


def automl(db: Session, user: User, *, dataset_id: str, version: int | None, task: str, target: str,
           features: list[str] | None, split: dict) -> dict:
    """Train every model of the task with its default parameters on the same split; the caller compares them."""
    if task not in TASKS:
        raise ValidationFailed("Task must be classification or regression", details=[{"field": "task", "message": "unknown"}])
    tag = new_id()[:6]
    exps = []
    for mtype, (mtask, label, _) in MODELS.items():
        if mtask != task:
            continue
        e = create_experiment(db, user, name=f"AutoML {tag} · {label}", dataset_id=dataset_id, version=version, task=task,
                              model_type=mtype, target=target, features=features, split=split, params={})
        exps.append(e)
    for e in exps:
        start(db, e)
    db.expire_all()
    out = [experiment_out(db, db.get(Experiment, e.id)) for e in exps]
    key = "r2" if task == "regression" else "f1_macro"
    done = [x for x in out if x["status"] == "succeeded" and x["metrics"].get(key) is not None]
    leader = max(done, key=lambda x: x["metrics"][key])["id"] if done else None
    return {"group": f"AutoML {tag}", "metric": key, "leader_id": leader, "experiments": out}

