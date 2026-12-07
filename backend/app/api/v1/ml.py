"""Machine learning: model catalogue, eligible datasets, experiments, comparison and model registry."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require
from app.db.session import get_db
from app.models import User
from app.services import ml as svc
from app.services.runs import request_cancel

router = APIRouter(prefix="/ml", tags=["machine learning"])


class ExperimentCreate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    dataset_id: str
    dataset_version: int | None = Field(default=None, ge=1)
    task: str
    model_type: str
    target: str
    features: list[str] | None = None
    split: dict = Field(default_factory=dict)
    params: dict = Field(default_factory=dict)


class RegisterBody(BaseModel):
    name: str = Field(max_length=80)
    description: str | None = Field(default=None, max_length=2000)


class StageBody(BaseModel):
    stage: str


@router.get("/catalog", summary="Available models and their parameters")
def catalog(_: User = Depends(require("ml.read"))):
    return svc.model_catalog()


@router.get("/summary")
def summary(db: Session = Depends(get_db), _: User = Depends(require("ml.read"))):
    return svc.summary(db)


@router.get("/datasets", summary="Datasets that can be used for training, with their usable columns")
def datasets(db: Session = Depends(get_db), user: User = Depends(require("ml.read"))):
    return svc.eligible_datasets(db, user)


@router.get("/experiments", summary="Experiments, newest first (ids=a,b,… to compare a selection)")
def experiments(ids: str | None = Query(None), db: Session = Depends(get_db), _: User = Depends(require("ml.read"))):
    return svc.list_experiments(db, [i for i in ids.split(",") if i] if ids else None)


@router.post("/experiments", status_code=202, summary="Train a model in the background")
def create(body: ExperimentCreate, db: Session = Depends(get_db), user: User = Depends(require("ml.write"))):
    e = svc.create_experiment(db, user, name=body.name, dataset_id=body.dataset_id, version=body.dataset_version, task=body.task,
                              model_type=body.model_type, target=body.target, features=body.features, split=body.split,
                              params=body.params)
    return svc.experiment_out(db, svc.start(db, e))


@router.get("/experiments/{exp_id}")
def experiment(exp_id: str, db: Session = Depends(get_db), _: User = Depends(require("ml.read"))):
    return svc.experiment_out(db, svc.get_experiment(db, exp_id), detail=True)


@router.post("/experiments/{exp_id}/rerun", status_code=202, summary="Train again with exactly the same inputs")
def rerun(exp_id: str, db: Session = Depends(get_db), user: User = Depends(require("ml.write"))):
    e = svc.rerun(db, user, svc.get_experiment(db, exp_id))
    return svc.experiment_out(db, svc.start(db, e))


@router.post("/experiments/{exp_id}/cancel")
def cancel(exp_id: str, db: Session = Depends(get_db), _: User = Depends(require("ml.write"))):
    e = svc.get_experiment(db, exp_id)
    request_cancel(e)
    db.commit()
    return svc.experiment_out(db, e)


@router.post("/experiments/{exp_id}/register", status_code=201, summary="Add the trained model to the registry")
def register(exp_id: str, body: RegisterBody, db: Session = Depends(get_db), user: User = Depends(require("ml.register"))):
    mv = svc.register(db, user, svc.get_experiment(db, exp_id), name=body.name, description=body.description)
    db.commit()
    return {"id": mv.id, "name": mv.name, "version": mv.version, "stage": mv.stage}


@router.get("/models", summary="Model registry: models and their versions")
def models(db: Session = Depends(get_db), _: User = Depends(require("ml.read"))):
    return svc.models_out(db)


@router.post("/models/{mv_id}/stage", summary="Move a version to staging, production or archived")
def stage(mv_id: str, body: StageBody, db: Session = Depends(get_db), user: User = Depends(require("ml.register"))):
    mv = svc.set_stage(db, user, svc.get_model_version(db, mv_id), body.stage)
    db.commit()
    return {"id": mv.id, "name": mv.name, "version": mv.version, "stage": mv.stage}


# ── analyst: use the models ──
class PredictBody(BaseModel):
    rows: list[dict] = Field(min_length=1, max_length=1000)


class ScoreBody(BaseModel):
    dataset_id: str
    dataset_version: int | None = Field(default=None, ge=1)
    output_name: str = Field(max_length=120)
    column: str = "prediction"


class AutoMLBody(BaseModel):
    dataset_id: str
    dataset_version: int | None = Field(default=None, ge=1)
    task: str
    target: str
    features: list[str] | None = None
    split: dict = Field(default_factory=dict)


@router.post("/models/{mv_id}/predict", summary="What-if predictions for rows typed in by the user")
def predict(mv_id: str, body: PredictBody, db: Session = Depends(get_db), user: User = Depends(require("ml.read"))):
    return svc.predict(db, user, svc.get_model_version(db, mv_id), body.rows)


@router.post("/models/{mv_id}/score", status_code=201, summary="Score every row of a dataset → new Gold dataset version")
def score(mv_id: str, body: ScoreBody, db: Session = Depends(get_db), user: User = Depends(require("ml.write"))):
    out = svc.score_dataset(db, user, svc.get_model_version(db, mv_id), dataset_id=body.dataset_id, version=body.dataset_version,
                            output_name=body.output_name, column=body.column)
    db.commit()
    return out


@router.post("/automl", status_code=202, summary="Train every model of the task on the same split and pick the best")
def automl(body: AutoMLBody, db: Session = Depends(get_db), user: User = Depends(require("ml.write"))):
    return svc.automl(db, user, dataset_id=body.dataset_id, version=body.dataset_version, task=body.task, target=body.target,
                      features=body.features, split=body.split)

