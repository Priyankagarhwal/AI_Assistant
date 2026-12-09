"""Retrieval pipeline: dense + BM25 -> Reciprocal Rank Fusion -> dedupe -> rerank -> top-k.

    question ─┬─► dense (Chroma, cosine) top-N ─┐
              └─► BM25 keywords        top-N ─┴─► RRF fusion ─► drop near-duplicates
                                                  ─► cross-encoder rerank ─► relevance gate ─► top-k

Every stage is switchable from settings (or per call) so eval can compare them.
"""

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from langchain_core.documents import Document

from app.config.settings import settings
from app.database.chroma_db import get_vector_db
from app.rag import bm25


@dataclass
class RetrievedChunk:
    doc: Document
    score: float  # final score used for ordering (rerank > dense > rrf)
    dense_score: Optional[float] = None
    bm25_rank: Optional[int] = None
    dense_rank: Optional[int] = None
    rrf_score: float = 0.0
    rerank_score: Optional[float] = None


@dataclass
class RetrievalResult:
    chunks: List[RetrievedChunk]
    timings: Dict[str, float] = field(default_factory=dict)
    mode: str = "hybrid"
    reranked: bool = False


def _key(doc: Document) -> str:
    m = doc.metadata
    return f"{m.get('document_id')}:{m.get('chunk')}"


def _jaccard(a: str, b: str) -> float:
    ta, tb = set(bm25.tokenize(a)), set(bm25.tokenize(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def dense_search(workspace_id: str, query: str, k: int) -> List[Tuple[Document, float]]:
    return get_vector_db().similarity_search_with_relevance_scores(
        query, k=k, filter={"workspace_id": workspace_id}
    )


def retrieve_detailed(
    workspace_id: str,
    query: str,
    k: Optional[int] = None,
    mode: Optional[str] = None,
    use_reranker: Optional[bool] = None,
    min_score: Optional[float] = None,
    dense_weight: Optional[float] = None,
    bm25_weight: Optional[float] = None,
    min_rerank_score: Optional[float] = None,
    reranker_model: Optional[str] = None,
) -> RetrievalResult:
    k = k or settings.RETRIEVAL_K
    mode = mode or settings.RETRIEVAL_MODE
    use_reranker = settings.ENABLE_RERANKER if use_reranker is None else use_reranker
    min_score = settings.MIN_RELEVANCE_SCORE if min_score is None else min_score
    dense_weight = settings.DENSE_RRF_WEIGHT if dense_weight is None else dense_weight
    bm25_weight = settings.BM25_RRF_WEIGHT if bm25_weight is None else bm25_weight
    min_rerank_score = settings.MIN_RERANK_SCORE if min_rerank_score is None else min_rerank_score
    n = max(settings.RETRIEVAL_CANDIDATES, k)
    timings: Dict[str, float] = {}

    # 1. Candidate generation
    t = time.perf_counter()
    dense = dense_search(workspace_id, query, n)
    timings["dense_ms"] = _ms(t)

    keyword: List[Tuple[Document, float]] = []
    if mode == "hybrid":
        t = time.perf_counter()
        keyword = bm25.search(workspace_id, query, n)
        timings["bm25_ms"] = _ms(t)

    # 2. (Weighted) Reciprocal Rank Fusion: score = sum w/(RRF_K + rank). Rank-based, so the
    # incomparable scales of cosine and BM25 scores never need to be normalised.
    chunks: Dict[str, RetrievedChunk] = {}
    for rank, (doc, score) in enumerate(dense, start=1):
        c = chunks.setdefault(_key(doc), RetrievedChunk(doc=doc, score=0.0))
        c.dense_score, c.dense_rank = float(score), rank
        c.rrf_score += dense_weight / (settings.RRF_K + rank)
    for rank, (doc, _) in enumerate(keyword, start=1):
        c = chunks.setdefault(_key(doc), RetrievedChunk(doc=doc, score=0.0))
        c.bm25_rank = rank
        c.rrf_score += bm25_weight / (settings.RRF_K + rank)
    fused = sorted(chunks.values(), key=lambda c: c.rrf_score, reverse=True)

    # 3. Drop near-duplicates (overlapping chunks, repeated headers/boilerplate).
    unique: List[RetrievedChunk] = []
    for c in fused:
        if all(_jaccard(c.doc.page_content, u.doc.page_content) < settings.DEDUP_JACCARD for u in unique):
            unique.append(c)

    # 4. Rerank + relevance gate
    reranked = False
    if use_reranker and unique:
        from app.rag.reranker import rerank_scores

        t = time.perf_counter()
        scores = rerank_scores(query, [c.doc.page_content for c in unique], reranker_model)
        timings["rerank_ms"] = _ms(t)
        for c, s in zip(unique, scores):
            c.rerank_score = s
            c.score = s
        final = [c for c in unique if c.score >= min_rerank_score]
        final.sort(key=lambda c: c.score, reverse=True)
        reranked = True
    else:
        best_dense = max((c.dense_score or 0.0 for c in unique), default=0.0)
        if best_dense < min_score:
            final = []  # nothing semantically close: treat the question as off-topic
        else:
            # Keep keyword matches, and dense-only chunks that clear the threshold.
            final = [
                c for c in unique
                if c.bm25_rank is not None or (c.dense_score or 0.0) >= min_score
            ]
        for c in final:
            c.score = c.dense_score if c.dense_score is not None else c.rrf_score

    return RetrievalResult(chunks=final[:k], timings=timings, mode=mode, reranked=reranked)


def retrieve(
    workspace_id: str,
    query: str,
    k: Optional[int] = None,
    min_score: Optional[float] = None,
    **kwargs,
) -> List[Tuple[Document, float]]:
    """Top-k relevant chunks of one workspace as (document, score) pairs."""
    result = retrieve_detailed(workspace_id, query, k=k, min_score=min_score, **kwargs)
    return [(c.doc, c.score) for c in result.chunks]


def get_workspace_chunks(workspace_id: str) -> List[Document]:
    """Every chunk in a workspace, in document/page/chunk order (summaries, BM25)."""
    data = get_vector_db().get(
        where={"workspace_id": workspace_id}, include=["documents", "metadatas"]
    )
    docs = [
        Document(page_content=text, metadata=meta or {})
        for text, meta in zip(data["documents"], data["metadatas"])
    ]
    docs.sort(
        key=lambda d: (
            d.metadata.get("filename", ""),
            d.metadata.get("page", 0),
            d.metadata.get("chunk", 0),
        )
    )
    return docs
