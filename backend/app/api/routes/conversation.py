from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.services import conversation_service as convs
from app.services.workspace_service import get_workspace

router = APIRouter(prefix="/conversations", tags=["Conversations"])


class NewConversation(BaseModel):
    workspace_id: str
    title: Optional[str] = Field(None, max_length=120)


class RenameConversation(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)


def _get(db: Session, conversation_id: str):
    conv = convs.get_conversation(db, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conv


@router.get("/")
def list_conversations(workspace_id: str, db: Session = Depends(get_db)):
    return [convs.conversation_to_dict(c) for c in convs.list_conversations(db, workspace_id)]


@router.post("/", status_code=201)
def create(req: NewConversation, db: Session = Depends(get_db)):
    if get_workspace(db, req.workspace_id) is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return convs.conversation_to_dict(convs.create_conversation(db, req.workspace_id, req.title or "New chat"))


@router.get("/{conversation_id}")
def get_one(conversation_id: str, db: Session = Depends(get_db)):
    return convs.conversation_to_dict(_get(db, conversation_id), with_messages=True)


@router.patch("/{conversation_id}")
def rename(conversation_id: str, req: RenameConversation, db: Session = Depends(get_db)):
    conv = _get(db, conversation_id)
    conv.title = req.title.strip()
    db.commit()
    db.refresh(conv)
    return convs.conversation_to_dict(conv)


@router.delete("/{conversation_id}")
def delete(conversation_id: str, db: Session = Depends(get_db)):
    db.delete(_get(db, conversation_id))
    db.commit()
    return {"success": True}
