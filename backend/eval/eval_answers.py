"""End-to-end answer evaluation with an LLM judge (RAGAS-style metrics, no extra deps).

    python -m eval.eval_answers eval/questions.example.json --out eval/answers.json

For every answerable question it runs the full pipeline (rewrite -> hybrid retrieval ->
rerank -> answer -> citation validation) and reports:

  * faithfulness       - share of the answer's claims supported by the retrieved context
                         (LLM judge). Low = hallucination.
  * answer relevance   - does the answer actually address the question (LLM judge)
  * correctness        - agreement with "reference_answer", if the question has one
  * citation precision - share of cited passages that come from a labelled answer page
  * grounded rate      - share of answers with at least one valid citation
For unanswerable questions it checks the system said "not found" instead of guessing.

Caveat worth knowing (and saying in an interview): a judge from the same model family
is biased towards its own answers, so treat scores as relative (config A vs B), and
spot-check a sample by hand.
"""

import argparse
import json
import re
import statistics
import time

from app.rag import pipeline
from app.rag.chat import NOT_FOUND, _invoke, answer_question
from eval.metrics import citation_precision, relevant_set

JUDGE_PROMPT = """You grade answers produced by a document question-answering system.
Return ONLY a JSON object with these keys:
  "faithfulness": number 0-1, the share of factual claims in ANSWER that are supported by CONTEXT,
  "relevance":    number 0-1, how directly ANSWER addresses QUESTION,
  "correctness":  number 0-1 comparing ANSWER with REFERENCE, or null if REFERENCE is empty,
  "reason":       one short sentence.
Citation markers like [1] are not claims."""


def with_retry(fn, *args, tries: int = 5):
    """Free Groq tiers rate-limit hard; back off and retry instead of crashing the run."""
    for attempt in range(tries):
        try:
            return fn(*args)
        except Exception as exc:
            if attempt == tries - 1:
                raise
            wait = 10 * (attempt + 1)
            print(f"   (LLM call failed: {type(exc).__name__}; retrying in {wait}s)")
            time.sleep(wait)


def judge(question: str, context: str, answer: str, reference: str = "") -> dict:
    raw = with_retry(
        _invoke,
        JUDGE_PROMPT,
        f"QUESTION:\n{question}\n\nCONTEXT:\n{context}\n\nANSWER:\n{answer}\n\nREFERENCE:\n{reference}",
    )
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        return json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        return {}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("questions", nargs="?", default="eval/questions.example.json")
    parser.add_argument("--out")
    parser.add_argument("--sleep", type=float, default=2.0, help="seconds between questions (rate limits)")
    args = parser.parse_args()

    with open(args.questions, encoding="utf-8") as f:
        data = json.load(f)
    ws = data["workspace_id"]

    rows, rejected, unanswerable = [], 0, 0
    for item in data["questions"]:
        q = item["question"]
        prepared = pipeline.prepare(ws, q, [], use_cache=False)
        raw = with_retry(answer_question, prepared.standalone, prepared.docs)
        time.sleep(args.sleep)
        answer, sources, grounded = pipeline.finalize(raw, prepared)
        rel = relevant_set(item)

        if not rel:
            unanswerable += 1
            ok = answer.strip() == NOT_FOUND
            rejected += ok
            print(f"{'REJECTED' if ok else 'ANSWERED'}  {q}")
            continue

        context = "\n\n".join(f"[{s['id']}] {c.doc.page_content}" for s, c in zip(sources, prepared.chunks))
        verdict = judge(q, context, answer, item.get("reference_answer", ""))
        cited = [(s["filename"], s["page"]) for s in sources if s.get("cited")]
        row = {
            "question": q,
            "answer": answer,
            "grounded": grounded,
            "faithfulness": verdict.get("faithfulness"),
            "relevance": verdict.get("relevance"),
            "correctness": verdict.get("correctness"),
            "citation_precision": citation_precision(cited, rel),
            "reason": verdict.get("reason"),
            "latency_ms": pipeline.total_ms(prepared),
        }
        rows.append(row)
        print(f"faith={row['faithfulness']} rel={row['relevance']} cite_p={row['citation_precision']}  {q}")

    def mean(key):
        vals = [r[key] for r in rows if isinstance(r[key], (int, float))]
        return round(statistics.mean(vals), 3) if vals else None

    summary = {
        "n_answerable": len(rows),
        "faithfulness": mean("faithfulness"),
        "answer_relevance": mean("relevance"),
        "correctness": mean("correctness"),
        "citation_precision": mean("citation_precision"),
        "grounded_rate": round(sum(r["grounded"] for r in rows) / len(rows), 3) if rows else None,
        "unanswerable_rejected": f"{rejected}/{unanswerable}" if unanswerable else None,
        "mean_latency_ms": mean("latency_ms"),
    }
    print("\n" + json.dumps(summary, indent=2))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"summary": summary, "rows": rows}, f, indent=2)


if __name__ == "__main__":
    main()
