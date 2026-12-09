from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.database.models import Conversation, Document, Message, Workspace

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/")
def get_dashboard(db: Session = Depends(get_db)):
    answers = db.query(Message).filter(Message.role == "assistant")
    avg_latency = answers.with_entities(func.avg(Message.latency_ms)).scalar()
    return {
        "total_workspaces": db.query(Workspace).count(),
        "total_documents": db.query(Document).count(),
        "total_conversations": db.query(Conversation).count(),
        "total_chats": answers.count(),
        "thumbs_up": answers.filter(Message.feedback == 1).count(),
        "thumbs_down": answers.filter(Message.feedback == -1).count(),
        "ungrounded_answers": answers.filter(Message.grounded.is_(False)).count(),
        "cache_hits": answers.filter(Message.cached.is_(True)).count(),
        "avg_latency_ms": round(avg_latency, 1) if avg_latency else None,
    }
