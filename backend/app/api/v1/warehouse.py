"""PostgreSQL warehouse: history of the publications of the Gold star schema."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import require
from app.db.session import get_db
from app.models import User
from app.services import warehouse

router = APIRouter(prefix="/warehouse", tags=["warehouse"])


@router.get("/publications", summary="Publications to the warehouse, newest first")
def publications(db: Session = Depends(get_db), _: User = Depends(require("pipelines.read"))):
    return [{"id": p.id, "pipeline_id": p.pipeline_id, "pipeline_name": p.pipeline_name, "run_id": p.run_id, "status": p.status, "tables": p.tables or [],
             "error_message": p.error_message, "started_at": p.started_at, "finished_at": p.finished_at} for p in warehouse.history(db)]
