"""Ranking metrics. Every function takes the ranked list of retrieved (filename, page)
pairs and the set of relevant pairs for one question."""

import math
from typing import List, Optional, Sequence, Set, Tuple

Hit = Tuple[str, int]


def relevant_set(item: dict) -> Set[Hit]:
    """Supports {"filename", "page"} and {"filename", "pages": [..]} (answer spans pages)."""
    if item.get("filename") is None:
        return set()
    pages = item.get("pages") or ([item["page"]] if item.get("page") is not None else [])
    return {(item["filename"], int(p)) for p in pages}


def first_relevant_rank(ranked: Sequence[Hit], relevant: Set[Hit]) -> Optional[int]:
    return next((i for i, h in enumerate(ranked, start=1) if h in relevant), None)


def hit_at_k(ranked: Sequence[Hit], relevant: Set[Hit]) -> float:
    return 1.0 if first_relevant_rank(ranked, relevant) else 0.0


def reciprocal_rank(ranked: Sequence[Hit], relevant: Set[Hit]) -> float:
    rank = first_relevant_rank(ranked, relevant)
    return 1.0 / rank if rank else 0.0


def recall_at_k(ranked: Sequence[Hit], relevant: Set[Hit]) -> float:
    return len(set(ranked) & relevant) / len(relevant) if relevant else 0.0


def ndcg_at_k(ranked: Sequence[Hit], relevant: Set[Hit]) -> float:
    """Binary-relevance nDCG; repeated chunks from the same page count once."""
    seen: Set[Hit] = set()
    dcg = 0.0
    for i, h in enumerate(ranked, start=1):
        if h in relevant and h not in seen:
            dcg += 1.0 / math.log2(i + 1)
            seen.add(h)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(relevant), len(ranked)) + 1))
    return dcg / ideal if ideal else 0.0


def citation_precision(cited: List[Hit], relevant: Set[Hit]) -> Optional[float]:
    """Share of cited passages that really come from a page containing the answer."""
    if not cited:
        return None
    return sum(1 for c in cited if c in relevant) / len(cited)
