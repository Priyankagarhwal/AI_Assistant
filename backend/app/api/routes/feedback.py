import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.database.models import Conversation, Message
from app.rag import answer_cache
from app.rag.chat import NOT_FOUND

router = APIRouter(tags=["Feedback"])


class Feedback(BaseModel):
    value: int = Field(..., ge=-1, le=1)  # +1 helpful, -1 not helpful, 0 clear
    comment: Optional[str] = Field(None, max_length=1000)


@router.post("/messages/{message_id}/feedback")
def give_feedback(message_id: str, req: Feedback, db: Session = Depends(get_db)):
    msg = db.query(Message).filter(Message.message_id == message_id, Message.role == "assistant").first()
    if msg is None:
        raise HTTPException(status_code=404, detail="Message not found.")

    msg.feedback = req.value or None
    msg.feedback_comment = req.comment
    db.commit()

    workspace_id = msg.conversation.workspace_id
    learned = False
    if req.value == 1 and msg.grounded and not msg.cached and msg.content.strip() != NOT_FOUND:
        cited = [s for s in json.loads(msg.sources_json or "[]") if s.get("cited")]
        if cited:
            answer_cache.remember(workspace_id, message_id, msg.standalone_question or "", msg.content, cited)
            learned = True
    elif req.value != 1:
        answer_cache.forget(message_id)

    return {"success": True, "feedback": msg.feedback, "added_to_verified_answers": learned}


@router.get("/feedback/export")
def export_feedback(workspace_id: str, value: int = -1, db: Session = Depends(get_db)):
    """Rated answers as eval cases. Thumbs-down answers are the most valuable test set:
    fix retrieval/prompting until they pass, and keep them so they never regress."""
    rows = (
        db.query(Message)
        .join(Conversation)
        .filter(Conversation.workspace_id == workspace_id, Message.feedback == value)
        .order_by(Message.created_at)
        .all()
    )
    return [
        {
            "question": m.standalone_question,
            "answer": m.content,
            "comment": m.feedback_comment,
            "sources": [
                {"filename": s["filename"], "page": s["page"]}
                for s in json.loads(m.sources_json or "[]") if s.get("cited")
            ],
        }
        for m in rows
    ]
