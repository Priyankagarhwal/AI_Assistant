"""Per-workspace BM25 keyword index.

Dense embeddings capture meaning but are weak on exact tokens: course codes
("CSPC-31"), roll numbers, names, acronyms, section numbers. BM25 scores exact term
overlap, so combining both (hybrid search) fixes the most common RAG retrieval misses.

The index is built lazily from the chunks already stored in Chroma and cached per
workspace. Every ingest/delete bumps the workspace's version, which invalidates it.
"""

import re
import threading
from collections import defaultdict
from typing import Dict, List, Tuple

from langchain_core.documents import Document

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "to", "of", "in", "on", "for",
    "and", "or", "with", "as", "by", "at", "it", "this", "that", "what", "which", "who",
    "how", "when", "where", "why", "do", "does", "did", "can", "i", "me", "my", "you",
    "your", "we", "our", "about", "from", "tell", "please", "kya", "hai", "ka", "ki", "ke",
}

_versions: Dict[str, int] = defaultdict(int)
_cache: Dict[str, Tuple[int, object, List[Document]]] = {}
_lock = threading.Lock()


def tokenize(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]


def invalidate(workspace_id: str) -> None:
    with _lock:
        _versions[workspace_id] += 1
        _cache.pop(workspace_id, None)


def invalidate_all() -> None:
    with _lock:
        for ws in list(_versions):
            _versions[ws] += 1
        _cache.clear()


def _get_index(workspace_id: str):
    from rank_bm25 import BM25Okapi

    from app.rag.retriever import get_workspace_chunks

    with _lock:
        version = _versions[workspace_id]
        cached = _cache.get(workspace_id)
        if cached and cached[0] == version:
            return cached[1], cached[2]

    docs = get_workspace_chunks(workspace_id)
    corpus = [tokenize(d.page_content) for d in docs]
    index = BM25Okapi(corpus) if docs else None

    with _lock:
        if _versions[workspace_id] == version:  # nothing changed while we were building
            _cache[workspace_id] = (version, index, docs)
    return index, docs


def search(workspace_id: str, query: str, k: int) -> List[Tuple[Document, float]]:
    """Top-k chunks by BM25. Chunks sharing no query term are never returned."""
    tokens = tokenize(query)
    if not tokens:
        return []
    index, docs = _get_index(workspace_id)
    if index is None:
        return []
    scores = index.get_scores(tokens)
    query_terms = set(tokens)
    ranked = sorted(range(len(docs)), key=lambda i: scores[i], reverse=True)
    results = []
    for i in ranked:
        # BM25 IDF can be <= 0 for terms that appear in most chunks of a tiny corpus, so
        # "has at least one query term" is the reliable check for keyword relevance.
        if not query_terms & set(tokenize(docs[i].page_content)):
            continue
        results.append((docs[i], float(scores[i])))
        if len(results) >= k:
            break
    return results
