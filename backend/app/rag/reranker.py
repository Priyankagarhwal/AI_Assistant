"""Cross-encoder reranking.

A bi-encoder (the embedding model) encodes question and chunk separately, so it is fast
but coarse. A cross-encoder reads the question and the chunk *together* and outputs one
relevance score, which is far more precise but too slow to run over a whole collection.
So we use it only on the ~20-30 fused candidates: retrieve broadly, then rerank precisely.
"""

import math
from functools import lru_cache
from typing import List, Optional, Sequence

from app.config.settings import settings


@lru_cache
def get_reranker(model_name: Optional[str] = None):
    from sentence_transformers import CrossEncoder

    return CrossEncoder(model_name or settings.RERANKER_MODEL, device="cpu")


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def rerank_scores(query: str, passages: Sequence[str], model_name: Optional[str] = None) -> List[float]:
    """Relevance of each passage to the query, as a probability in [0, 1]."""
    if not passages:
        return []
    raw = get_reranker(model_name).predict([(query, p) for p in passages], show_progress_bar=False)
    scores = [float(s) for s in raw]
    # Depending on the sentence-transformers version, predict() returns logits or
    # probabilities. Normalise to probabilities so one threshold works for both.
    if any(s < 0.0 or s > 1.0 for s in scores):
        scores = [_sigmoid(s) for s in scores]
    return scores
