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
    "dense+rerank": {"mode": "dense", "use_reranker": True},
    "hybrid+rerank": {"mode": "hybrid", "use_reranker": True},
}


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("questions", nargs="?", default="eval/questions.example.json")
    parser.add_argument("--configs", default=",".join(CONFIGS), help="comma list of " + ", ".join(CONFIGS))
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

    cols = [f"hit@{k}", "mrr", f"recall@{k}", f"ndcg@{k}", "rejected_unanswerable", "mean_latency_ms"]
    print("\n" + "config".ljust(15) + "".join(c.rjust(22) for c in cols))
    for name, r in results.items():
        print(name.ljust(15) + "".join(str(r[c]).rjust(22) for c in cols))

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"k": k, "results": results}, f, indent=2)
        print(f"\nSaved to {args.out}")


if __name__ == "__main__":
    main()
