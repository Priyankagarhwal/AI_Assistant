import json
from typing import Iterator, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config.settings import settings
from app.core.logger import logger
from app.database.database import SessionLocal, get_db
from app.database.models import Conversation, Message
from app.rag import pipeline
from app.rag.chat import LLMNotConfiguredError, answer_question, make_title, stream_answer
from app.services import conversation_service as convs
from app.services.workspace_service import get_workspace

router = APIRouter(prefix="/chat", tags=["Chat"])


class Turn(BaseModel):
    question: str
    answer: str


class ChatRequest(BaseModel):
    workspace_id: str
    question: str = Field(..., min_length=1, max_length=2000)
    # Continue an existing thread. Omit to start a new one (its id is returned).
    conversation_id: Optional[str] = None
    # Client-side turns; only used when the conversation has no stored history
    # (kept for API clients of v1).
    history: List[Turn] = Field(default_factory=list)
    # Replace the last answer of the conversation with a fresh one.
    regenerate: bool = False


def _load_conversation(db: Session, req: ChatRequest) -> Conversation:
    if get_workspace(db, req.workspace_id) is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if req.conversation_id:
        conv = convs.get_conversation(db, req.conversation_id)
        if conv is None or conv.workspace_id != req.workspace_id:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return conv
    return convs.create_conversation(db, req.workspace_id)


def _history_for(conv: Conversation, req: ChatRequest):
    stored = convs.recent_history(conv, settings.MAX_HISTORY_TURNS)
    if stored:
        return stored
    return [(t.question, t.answer) for t in req.history[-settings.MAX_HISTORY_TURNS:]]


def _save_turn(db, conv, prepared, question, answer, sources, grounded, timings) -> Message:
    is_first = not conv.messages
    convs.add_message(db, conv, "user", question)
    msg = convs.add_message(
        db,
        conv,
        "assistant",
        answer,
        standalone_question=prepared.standalone,
        sources_json=json.dumps(sources),
        grounded=grounded,
        cached=bool(prepared.cached),
        latency_ms=timings.get("total_ms"),
        timings_json=json.dumps(timings),
    )
    if is_first or conv.title == "New chat":
        conv.title = make_title(question)
        db.commit()
    db.refresh(conv)
    convs.maybe_update_memory(db, conv)
    return msg


def _response(conv, msg, prepared, question, answer, sources, grounded, timings) -> dict:
    return {
        "workspace_id": conv.workspace_id,
        "conversation_id": conv.conversation_id,
        "title": conv.title,
        "message_id": msg.message_id,
        "question": question,
        "standalone_question": prepared.standalone,
        "answer": answer,
        "sources": sources,
        "grounded": grounded,
        "cached": bool(prepared.cached),
        "timings": timings,
    }


# Plain `def`: the Groq and embedding calls are blocking, so this runs in the thread pool.
@router.post("/")
def chat(req: ChatRequest, db: Session = Depends(get_db)):
    conv = _load_conversation(db, req)
    if req.regenerate:
        convs.drop_last_turn(db, conv)
    question = req.question.strip()

    try:
        prepared = pipeline.prepare(
            req.workspace_id, question, _history_for(conv, req), conv.memory_summary,
            use_cache=not req.regenerate,
        )
        raw = "" if prepared.cached else answer_question(prepared.standalone, prepared.docs)
        timings = dict(prepared.timings)
        answer, sources, grounded = pipeline.finalize(raw, prepared)
        timings["total_ms"] = pipeline.total_ms(prepared)
    except LLMNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # Groq rate limit / network errors
        logger.exception("Chat failed")
        raise HTTPException(status_code=502, detail="The language model request failed.") from exc

    msg = _save_turn(db, conv, prepared, question, answer, sources, grounded, timings)
    return _response(conv, msg, prepared, question, answer, sources, grounded, timings)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("/stream")
def chat_stream(req: ChatRequest, db: Session = Depends(get_db)):
    """Same as POST /chat/ but streams the answer as Server-Sent Events:

    meta  -> {conversation_id, standalone_question, sources, cached}   (before generation)
    token -> {t: "..."}                                                 (many)
    done  -> full cleaned answer, validated sources, timings, title, message_id
    error -> {detail}
    """
    conv = _load_conversation(db, req)
    if req.regenerate:
        convs.drop_last_turn(db, conv)
    conversation_id = conv.conversation_id
    question = req.question.strip()

    def events() -> Iterator[str]:
        # Own session: the request-scoped one may be closed before streaming ends.
        session = SessionLocal()
        parts: List[str] = []
        prepared = None
        try:
            c = convs.get_conversation(session, conversation_id)
            prepared = pipeline.prepare(
                req.workspace_id, question, _history_for(c, req), c.memory_summary,
                use_cache=not req.regenerate,
            )
            yield _sse("meta", {
                "conversation_id": conversation_id,
                "standalone_question": prepared.standalone,
                "sources": prepared.cached["sources"] if prepared.cached else pipeline.sources_for(prepared.chunks),
                "cached": bool(prepared.cached),
            })

            first_token_ms = None
            if prepared.cached:
                parts.append(prepared.cached["answer"])
                yield _sse("token", {"t": prepared.cached["answer"]})
            else:
                for piece in stream_answer(prepared.standalone, prepared.docs):
                    if first_token_ms is None:
                        first_token_ms = pipeline.total_ms(prepared)
                    parts.append(piece)
                    yield _sse("token", {"t": piece})

            timings = dict(prepared.timings)
            if first_token_ms is not None:
                timings["first_token_ms"] = first_token_ms
            answer, sources, grounded = pipeline.finalize("".join(parts), prepared)
            timings["total_ms"] = pipeline.total_ms(prepared)
            msg = _save_turn(session, c, prepared, question, answer, sources, grounded, timings)
            yield _sse("done", _response(c, msg, prepared, question, answer, sources, grounded, timings))
        except GeneratorExit:
            # Client pressed "stop" / closed the tab: keep what was generated so far.
            if prepared is not None and parts:
                try:
                    c = convs.get_conversation(session, conversation_id)
                    answer, sources, grounded = pipeline.finalize("".join(parts), prepared)
                    _save_turn(session, c, prepared, question, answer + " _(stopped)_",
                               sources, grounded, {"total_ms": pipeline.total_ms(prepared)})
                except Exception:
                    logger.exception("Could not save a stopped answer")
            raise
        except LLMNotConfiguredError as exc:
            yield _sse("error", {"detail": str(exc)})
        except Exception:
            logger.exception("Streaming chat failed")
            yield _sse("error", {"detail": "The language model request failed."})
        finally:
            session.close()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/history/{workspace_id}")
def get_chat_history(workspace_id: str, db: Session = Depends(get_db)):
    """Flat Q/A list across every conversation of a workspace, newest first."""
    items = []
    for conv in convs.list_conversations(db, workspace_id):
        for user, assistant in convs.turns(conv):
            items.append({
                "chat_id": assistant.message_id,
                "conversation_id": conv.conversation_id,
                "conversation_title": conv.title,
                "question": user.content,
                "answer": assistant.content,
                "feedback": assistant.feedback,
                "created_at": assistant.created_at,
            })
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items


@router.delete("/{chat_id}")
def delete_chat(chat_id: str, db: Session = Depends(get_db)):
    """Delete one Q/A pair (identified by the assistant message id)."""
    msg = db.query(Message).filter(Message.message_id == chat_id, Message.role == "assistant").first()
    if not msg:
        raise HTTPException(status_code=404, detail="Chat not found.")
    for user, assistant in convs.turns(msg.conversation):
        if assistant.message_id == chat_id:
            db.delete(user)
    db.delete(msg)
    db.commit()
    return {"success": True, "message": "Chat deleted successfully"}
