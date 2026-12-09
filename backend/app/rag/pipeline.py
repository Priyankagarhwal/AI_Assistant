"""One question, end to end:

  rewrite follow-up (uses recent turns + long-term memory)
    -> verified-answer cache?  -- hit -> reuse human-approved answer
    -> hybrid retrieval + rerank
    -> LLM answer (blocking or streamed)
    -> citation validation -> sources marked cited / not cited
"""

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from app.rag import answer_cache
from app.rag.chat import NOT_FOUND, condense_question, validate_citations
from app.rag.retriever import RetrievedChunk, retrieve_detailed


@dataclass
class Prepared:
    question: str
    standalone: str
    chunks: List[RetrievedChunk] = field(default_factory=list)
    timings: Dict[str, float] = field(default_factory=dict)
    cached: Optional[dict] = None
    started: float = field(default_factory=time.perf_counter)

    @property
    def docs(self):
        return [c.doc for c in self.chunks]


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def prepare(
    workspace_id: str,
    question: str,
    history: List[Tuple[str, str]],
    memory: str = "",
    use_cache: bool = True,
) -> Prepared:
    started = time.perf_counter()
    t = time.perf_counter()
    standalone = condense_question(question, history, memory)
    timings = {"rewrite_ms": _ms(t)} if (history or memory) else {}

    if use_cache:
        t = time.perf_counter()
        cached = answer_cache.lookup(workspace_id, standalone)
        timings["cache_ms"] = _ms(t)
        if cached:
            return Prepared(question, standalone, timings=timings, cached=cached, started=started)

    t = time.perf_counter()
    result = retrieve_detailed(workspace_id, standalone)
    timings.update(result.timings)
    timings["retrieve_ms"] = _ms(t)
    return Prepared(question, standalone, chunks=result.chunks, timings=timings, started=started)


def sources_for(chunks: List[RetrievedChunk], cited=None) -> List[dict]:
    # Numbered in the same order as the [n] markers the LLM was given.
    return [
        {
            "id": i,
            "document_id": c.doc.metadata.get("document_id"),
            "filename": c.doc.metadata.get("filename", "unknown"),
            "page": c.doc.metadata.get("page"),
            "score": round(c.score, 3),
            "dense_score": None if c.dense_score is None else round(c.dense_score, 3),
            "bm25_rank": c.bm25_rank,
            "rerank_score": None if c.rerank_score is None else round(c.rerank_score, 3),
            "cited": cited is None or i in cited,
            "snippet": c.doc.page_content[:300],
        }
        for i, c in enumerate(chunks, start=1)
    ]


def finalize(raw_answer: str, prepared: Prepared) -> Tuple[str, List[dict], bool]:
    """Returns (clean answer, sources, grounded)."""
    if prepared.cached:
        return prepared.cached["answer"], prepared.cached["sources"], True
    answer = raw_answer.strip()
    if not prepared.chunks or answer == NOT_FOUND:
        return answer or NOT_FOUND, sources_for(prepared.chunks, cited=set()), True
    clean, cited = validate_citations(answer, len(prepared.chunks))
    # An answer that cites nothing may contain unsupported claims: the UI warns about it.
    return clean, sources_for(prepared.chunks, cited), bool(cited)


def total_ms(prepared: Prepared) -> float:
    return _ms(prepared.started)
