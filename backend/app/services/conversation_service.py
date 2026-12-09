import json
import uuid
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from app.config.settings import settings
from app.core.logger import logger
from app.database.models import Conversation, Message


def create_conversation(db: Session, workspace_id: str, title: str = "New chat") -> Conversation:
    conv = Conversation(
        conversation_id=str(uuid.uuid4()),
        workspace_id=workspace_id,
        title=(title or "New chat").strip()[:120],
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def get_conversation(db: Session, conversation_id: str) -> Optional[Conversation]:
    return db.query(Conversation).filter(Conversation.conversation_id == conversation_id).first()


def list_conversations(db: Session, workspace_id: str) -> List[Conversation]:
    return (
        db.query(Conversation)
        .filter(Conversation.workspace_id == workspace_id)
        .order_by(Conversation.updated_at.desc())
        .all()
    )


def add_message(db: Session, conv: Conversation, role: str, content: str, **fields) -> Message:
    msg = Message(
        message_id=str(uuid.uuid4()),
        conversation_id=conv.conversation_id,
        role=role,
        content=content,
        **fields,
    )
    db.add(msg)
    conv.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(msg)
    return msg


def turns(conv: Conversation) -> List[Tuple[Message, Message]]:
    """(user message, assistant reply) pairs in order."""
    pairs, pending = [], None
    for m in conv.messages:
        if m.role == "user":
            pending = m
        elif m.role == "assistant" and pending is not None:
            pairs.append((pending, m))
            pending = None
    return pairs


def recent_history(conv: Conversation, n: int) -> List[Tuple[str, str]]:
    return [(u.content, a.content) for u, a in turns(conv)[-n:]] if n > 0 else []


def drop_last_turn(db: Session, conv: Conversation) -> None:
    """Used by "regenerate": remove the last question/answer pair."""
    pairs = turns(conv)
    if pairs:
        user, assistant = pairs[-1]
        db.delete(assistant)
        db.delete(user)
        db.commit()
        db.refresh(conv)


def maybe_update_memory(db: Session, conv: Conversation) -> None:
    """Fold turns that left the recent window into the rolling memory summary.

    Recent turns go to the LLM verbatim; older ones survive only as this summary, so
    long chats keep their context without the prompt growing without limit.
    """
    from app.rag.chat import update_memory

    pairs = turns(conv)
    old = pairs[conv.summarized_turns: max(0, len(pairs) - settings.MAX_HISTORY_TURNS)]
    if len(old) < settings.MEMORY_SUMMARY_EVERY:
        return
    try:
        conv.memory_summary = update_memory(
            conv.memory_summary, [(u.content, a.content) for u, a in old]
        )
        conv.summarized_turns += len(old)
        db.commit()
    except Exception as exc:  # memory is best effort; never fail the chat for it
        logger.warning("Memory update failed for %s: %s", conv.conversation_id, exc)
        db.rollback()


def message_to_dict(m: Message) -> dict:
    data = {
        "message_id": m.message_id,
        "conversation_id": m.conversation_id,
        "role": m.role,
        "content": m.content,
        "created_at": m.created_at,
    }
    if m.role == "assistant":
        data.update(
            standalone_question=m.standalone_question,
            sources=json.loads(m.sources_json or "[]"),
            grounded=m.grounded,
            cached=m.cached,
            latency_ms=m.latency_ms,
            timings=json.loads(m.timings_json or "{}"),
            feedback=m.feedback,
        )
    return data


def conversation_to_dict(conv: Conversation, with_messages: bool = False) -> dict:
    data = {
        "conversation_id": conv.conversation_id,
        "workspace_id": conv.workspace_id,
        "title": conv.title,
        "created_at": conv.created_at,
        "updated_at": conv.updated_at,
    }
    if with_messages:
        data["memory_summary"] = conv.memory_summary
        data["messages"] = [message_to_dict(m) for m in conv.messages]
    return data
