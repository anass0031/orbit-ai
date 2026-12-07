"""AI analyst: grounded questions over the datasets the user may read, answered by a local Ollama model."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require
from app.db.session import get_db
from app.models import User
from app.services import ai_analyst as svc
from app.services import llm

router = APIRouter(prefix="/ai", tags=["ai analyst"])


class AskBody(BaseModel):
    question: str = Field(max_length=1000)
    conversation_id: str | None = None


@router.get("/status", summary="Ollama reachability, model availability and the number of readable datasets")
def status(db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    st = llm.status()
    st.pop("models", None)
    st["readable_datasets"] = len(svc.readable_datasets(db, user))
    return st


@router.post("/ask", summary="Ask a question: plan → read-only SQL → explanation → number check")
def ask(body: AskBody, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    return svc.ask(db, user, body.question, body.conversation_id)


@router.get("/conversations")
def conversations(db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    return svc.conversations(db, user)


@router.get("/conversations/{conv_id}")
def conversation(conv_id: str, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    return svc.conversation_detail(db, user, conv_id)


@router.delete("/conversations/{conv_id}", status_code=204)
def delete(conv_id: str, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    svc.delete_conversation(db, user, conv_id)
    db.commit()


class FeedbackBody(BaseModel):
    rating: str
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/messages/{message_id}/feedback", summary="Rate an answer (up / down) with an optional comment")
def feedback(message_id: str, body: FeedbackBody, db: Session = Depends(get_db), user: User = Depends(require("ai.use"))):
    out = svc.feedback(db, user, message_id, body.rating, body.comment)
    db.commit()
    return out


@router.get("/stats", summary="Answer quality over the last N days (all users, aggregated)")
def stats(days: int = 30, db: Session = Depends(get_db), _: User = Depends(require("ai.use"))):
    return svc.stats(db, max(1, min(days, 365)))

