"""Compare retrieval configurations on a hand-labelled question set.

Run from backend/ (after uploading the PDFs referenced in the file):

    python -m eval.eval_retrieval eval/questions.example.json
    python -m eval.eval_retrieval eval/questions.json --configs dense,hybrid+rerank --out eval/results.json

Each question lists the file + page(s) that contain the answer ("page": 12 or
"pages": [12, 13]); questions with "filename": null must be *rejected*. For each
configuration it reports Hit@k, MRR, Recall@k, nDCG@k, the share of unanswerable
questions correctly rejected, and mean retrieval latency. No LLM calls, so it is free.
"""

import argparse
import json
import statistics
import time

from app.config.settings import settings
from app.rag.retriever import retrieve_detailed
from eval.metrics import hit_at_k, ndcg_at_k, recall_at_k, reciprocal_rank, relevant_set

CONFIGS = {
    "dense": {"mode": "dense", "use_reranker": False},
    "hybrid": {"mode": "hybrid", "use_reranker": False},
    "hybrid-dense2x": {"mode": "hybrid", "use_reranker": False, "dense_weight": 2.0},
    "hybrid+rerank": {"mode": "hybrid", "use_reranker": True},
    # Same reranker but no score cut-off: separates "bad ordering" from "bad threshold".
    "hybrid+rerank-nocut": {"mode": "hybrid", "use_reranker": True, "min_rerank_score": 0.0},
    # Stronger (and ~1 GB) reranker; opt in with --configs.
    "hybrid+bge-rerank": {"mode": "hybrid", "use_reranker": True, "min_rerank_score": 0.0,
                          "reranker_model": "BAAI/bge-reranker-base"},
}
DEFAULT_CONFIGS = ["dense", "hybrid", "hybrid-dense2x", "hybrid+rerank", "hybrid+rerank-nocut"]


def run_config(workspace_id: str, questions: list, k: int, cfg: dict, verbose: bool) -> dict:
    answerable = [q for q in questions if relevant_set(q)]
    unanswerable = [q for q in questions if not relevant_set(q)]
    scores = {"hit": [], "mrr": [], "recall": [], "ndcg": []}
    latencies = []
    misses = []

    for q in answerable:
        t = time.perf_counter()
        result = retrieve_detailed(workspace_id, q["question"], k=k, **cfg)
        latencies.append((time.perf_counter() - t) * 1000)
        ranked = [(c.doc.metadata.get("filename"), c.doc.metadata.get("page")) for c in result.chunks]
        rel = relevant_set(q)
        scores["hit"].append(hit_at_k(ranked, rel))
        scores["mrr"].append(reciprocal_rank(ranked, rel))
        scores["recall"].append(recall_at_k(ranked, rel))
        scores["ndcg"].append(ndcg_at_k(ranked, rel))
        if not scores["hit"][-1]:
            misses.append(q["question"])
        if verbose:
            print(f"   {'HIT ' if scores['hit'][-1] else 'MISS'} rr={scores['mrr'][-1]:.2f}  {q['question']}")

    rejected = 0
    for q in unanswerable:
        ok = not retrieve_detailed(workspace_id, q["question"], k=k, **cfg).chunks
        rejected += ok
        if verbose:
            print(f"   {'REJECTED' if ok else 'LEAKED  '}  {q['question']}")

    mean = lambda xs: round(statistics.mean(xs), 3) if xs else None
    return {
        f"hit@{k}": mean(scores["hit"]),
        "mrr": mean(scores["mrr"]),
        f"recall@{k}": mean(scores["recall"]),
        f"ndcg@{k}": mean(scores["ndcg"]),
        "rejected_unanswerable": f"{rejected}/{len(unanswerable)}" if unanswerable else None,
        "mean_latency_ms": round(statistics.mean(latencies), 1) if latencies else None,
        "n": len(answerable),
        "misses": misses,
    }


def calibrate(workspace_id: str, questions: list) -> dict:
    """Best dense cosine score per question. An off-topic question should score below
    every answerable one; the gap tells us where MIN_RELEVANCE_SCORE belongs."""
    from app.rag.retriever import dense_search

    def best(q):
        hits = dense_search(workspace_id, q["question"], 1)
        return round(float(hits[0][1]), 3) if hits else 0.0

    ans = sorted((best(q), q["question"]) for q in questions if relevant_set(q))
    una = sorted(((best(q), q["question"]) for q in questions if not relevant_set(q)), reverse=True)
    print("\n== relevance-threshold calibration (best dense cosine per question)")
    print("   lowest answerable :", ", ".join(f"{s} ({q[:40]})" for s, q in ans[:3]))
    print("   highest off-topic :", ", ".join(f"{s} ({q[:40]})" for s, q in una[:3]))
    if not ans or not una:
        return {}
    lo, hi = ans[0][0], una[0][0]
    if hi < lo:
        suggestion = round((hi + lo) / 2, 3)
        print(f"   separable: any MIN_RELEVANCE_SCORE between {hi} and {lo} rejects every off-topic "
              f"question and keeps every answerable one -> suggest {suggestion}")
    else:
        # Not separable: pick the cut that makes the fewest mistakes.
        cands = sorted({s for s, _ in ans} | {s for s, _ in una})
        def errors(t):
            return sum(s < t for s, _ in ans) + sum(s >= t for s, _ in una)
        suggestion = min(cands, key=errors)
        print(f"   overlapping scores; best cut {suggestion} still makes {errors(suggestion)} mistakes "
              f"(answerable lost: {sum(s < suggestion for s, _ in ans)})")
    return {"lowest_answerable": lo, "highest_unanswerable": hi, "suggested_min_relevance_score": suggestion}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("questions", nargs="?", default="eval/questions.example.json")
    parser.add_argument("--configs", default=",".join(DEFAULT_CONFIGS), help="comma list of " + ", ".join(CONFIGS))
    parser.add_argument("--out", help="write the results as JSON")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    with open(args.questions, encoding="utf-8") as f:
        data = json.load(f)
    k = data.get("k", settings.RETRIEVAL_K)

    results = {}
    for name in args.configs.split(","):
        print(f"\n== {name}")
        results[name] = run_config(data["workspace_id"], data["questions"], k, CONFIGS[name], args.verbose)

    calibration = calibrate(data["workspace_id"], data["questions"])

    cols = [f"hit@{k}", "mrr", f"recall@{k}", f"ndcg@{k}", "rejected_unanswerable", "mean_latency_ms"]
    print("\n" + "config".ljust(22) + "".join(c.rjust(12) for c in ["hit", "mrr", "recall", "ndcg", "rejected", "ms"]))
    for name, r in results.items():
        print(name.ljust(22) + "".join(str(r[c]).rjust(12) for c in cols))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"k": k, "results": results, "calibration": calibration}, f, indent=2)
        print(f"\nSaved to {args.out}")


if __name__ == "__main__":
    main()
