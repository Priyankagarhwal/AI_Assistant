"""Verified-answer cache: the "learning from feedback" loop.

When a user gives an answer a thumbs-up, its standalone question is embedded into a
separate Chroma collection together with the answer and its sources. A later question
that is semantically almost identical (cosine >= ANSWER_CACHE_MIN_SCORE) in the same
workspace is answered from this cache instantly, with the same citations.

The model itself is not retrained; the *system* improves from usage:
  * thumbs-up  -> answer becomes reusable (faster, consistent, already human-checked)
  * thumbs-down-> answer is removed from the cache and exported to the eval set
  * deleting a cited document removes every cached answer that relied on it,
    so the cache can never serve an answer whose evidence is gone.
"""

import json
from typing import List, Optional

from app.config.settings import settings
from app.core.logger import logger
from app.database.chroma_db import get_answer_db


def lookup(workspace_id: str, question: str) -> Optional[dict]:
    if not settings.ENABLE_ANSWER_CACHE:
        return None
    try:
        hits = get_answer_db().similarity_search_with_relevance_scores(
            question, k=1, filter={"workspace_id": workspace_id}
        )
    except Exception as exc:  # cache problems must never break chat
        logger.warning("Answer cache lookup failed: %s", exc)
        return None
    if not hits:
        return None
    doc, score = hits[0]
    if score < settings.ANSWER_CACHE_MIN_SCORE:
        return None
    meta = doc.metadata
    return {
        "answer": meta.get("answer", ""),
        "sources": json.loads(meta.get("sources", "[]")),
        "source_message_id": meta.get("message_id"),
        "matched_question": doc.page_content,
        "score": round(float(score), 3),
    }


def remember(workspace_id: str, message_id: str, question: str, answer: str, sources: List[dict]) -> None:
    doc_ids = sorted({s.get("document_id") for s in sources if s.get("document_id")})
    if not doc_ids:
        return  # only grounded, cited answers are worth reusing
    get_answer_db().add_texts(
        [question],
        metadatas=[{
            "workspace_id": workspace_id,
            "message_id": message_id,
            "answer": answer,
            "sources": json.dumps(sources),
            "document_ids": "," + ",".join(doc_ids) + ",",
        }],
        ids=[message_id],
    )


def forget(message_id: str) -> None:
    try:
        get_answer_db().delete(ids=[message_id])
    except Exception as exc:
        logger.warning("Answer cache delete failed: %s", exc)


def forget_document(document_id: str) -> None:
    try:
        db = get_answer_db()
        data = db.get(include=["metadatas"])
        stale = [
            i for i, m in zip(data["ids"], data["metadatas"])
            if f",{document_id}," in (m or {}).get("document_ids", "")
        ]
        if stale:
            db.delete(ids=stale)
    except Exception as exc:
        logger.warning("Answer cache cleanup failed: %s", exc)


def forget_workspace(workspace_id: str) -> None:
    try:
        get_answer_db().delete(where={"workspace_id": workspace_id})
    except Exception as exc:
        logger.warning("Answer cache cleanup failed: %s", exc)
