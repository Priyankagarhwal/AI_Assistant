"""End-to-end answer evaluation with an LLM judge (RAGAS-style metrics, no extra deps).

    python -m eval.eval_answers eval/questions.json --out eval/answers.json

For every answerable question it runs the full pipeline (rewrite -> hybrid retrieval ->
rerank -> answer -> citation validation) and reports:

  * faithfulness       - share of the answer's claims supported by the retrieved context
                         (LLM judge). Low = hallucination.
  * answer relevance   - does the answer actually address the question (LLM judge)
  * correctness        - agreement with "reference_answer", if the question has one
  * citation precision - share of cited passages that come from a labelled answer page
  * grounded rate      - share of answers with at least one valid citation
For unanswerable questions it checks the system said "not found" instead of guessing.

Results are saved after every question; re-running with the same --out resumes where it
stopped (use --fresh to start over). Free Groq tiers have a daily token budget per model,
so the judge uses a different model (JUDGE_MODEL) than the one answering.

Caveat worth knowing (and saying in an interview): an LLM judge is biased, especially
towards its own model family, so treat scores as relative (config A vs B), and spot-check
a sample by hand.
"""

import argparse
import json
import os
import re
import statistics
import time

from app.config.settings import settings
from app.rag import pipeline
from app.rag.chat import NOT_FOUND, answer_question
from eval.metrics import citation_precision, relevant_set

JUDGE_PROMPT = """You grade answers produced by a document question-answering system.
Return ONLY a JSON object with these keys:
  "faithfulness": number 0-1, the share of factual claims in ANSWER that are supported by CONTEXT,
  "relevance":    number 0-1, how directly ANSWER addresses QUESTION,
  "correctness":  number 0-1 comparing ANSWER with REFERENCE, or null if REFERENCE is empty,
  "reason":       one short sentence.
Citation markers like [1] are not claims."""


class DailyLimitReached(RuntimeError):
    pass


def with_retry(fn, *args, tries: int = 5):
    """Back off on per-minute rate limits; stop at once on a daily (TPD/RPD) limit."""
    for attempt in range(tries):
        try:
            return fn(*args)
        except Exception as exc:
            text = str(exc)
            if "per day" in text or "(TPD)" in text or "(RPD)" in text:
                raise DailyLimitReached(text) from exc
            if attempt == tries - 1:
                raise
            wait = 10 * (attempt + 1)
            print(f"   (LLM call failed: {type(exc).__name__}; retrying in {wait}s)")
            time.sleep(wait)


_judge_llm = None


def _judge_invoke(system: str, user: str) -> str:
    global _judge_llm
    if _judge_llm is None:
        from langchain_groq import ChatGroq

        kwargs = {"reasoning_effort": "low"} if "gpt-oss" in settings.JUDGE_MODEL else {}
        _judge_llm = ChatGroq(api_key=settings.GROQ_API_KEY, model=settings.JUDGE_MODEL, temperature=0, **kwargs)
    from langchain_core.messages import HumanMessage, SystemMessage

    return _judge_llm.invoke([SystemMessage(content=system), HumanMessage(content=user)]).content


def judge(question: str, context: str, answer: str, reference: str = "") -> dict:
    raw = with_retry(
        _judge_invoke,
        JUDGE_PROMPT,
        f"QUESTION:\n{question}\n\nCONTEXT:\n{context}\n\nANSWER:\n{answer}\n\nREFERENCE:\n{reference}",
    )
    match = re.search(r"\{.*\}", raw, re.S)
    try:
        return json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        return {}


def evaluate_one(ws: str, item: dict) -> dict:
    q = item["question"]
    prepared = pipeline.prepare(ws, q, [], use_cache=False)
    raw = with_retry(answer_question, prepared.standalone, prepared.docs)
    answer, sources, grounded = pipeline.finalize(raw, prepared)
    latency = pipeline.total_ms(prepared)
    rel = relevant_set(item)
    if not rel:
        return {"question": q, "answer": answer, "unanswerable": True,
                "rejected": answer.strip() == NOT_FOUND, "latency_ms": latency}

    context = "\n\n".join(f"[{s['id']}] {c.doc.page_content}" for s, c in zip(sources, prepared.chunks))
    verdict = judge(q, context, answer, item.get("reference_answer", ""))
    cited = [(s["filename"], s["page"]) for s in sources if s.get("cited")]
    return {
        "question": q,
        "answer": answer,
        "unanswerable": False,
        "grounded": grounded,
        "faithfulness": verdict.get("faithfulness"),
        "relevance": verdict.get("relevance"),
        "correctness": verdict.get("correctness"),
        "citation_precision": citation_precision(cited, rel),
        "reason": verdict.get("reason"),
        "latency_ms": latency,
    }


def summarise(rows: list) -> dict:
    ans = [r for r in rows if not r["unanswerable"]]
    una = [r for r in rows if r["unanswerable"]]

    def mean(key, src):
        vals = [r[key] for r in src if isinstance(r.get(key), (int, float))]
        return round(statistics.mean(vals), 3) if vals else None

    lat = sorted(r["latency_ms"] for r in rows)
    return {
        "n_answerable": len(ans),
        "faithfulness": mean("faithfulness", ans),
        "answer_relevance": mean("relevance", ans),
        "correctness": mean("correctness", ans),
        "citation_precision": mean("citation_precision", ans),
        "grounded_rate": round(sum(r["grounded"] for r in ans) / len(ans), 3) if ans else None,
        "unanswerable_rejected": f"{sum(r['rejected'] for r in una)}/{len(una)}" if una else None,
        "median_latency_ms": lat[len(lat) // 2] if lat else None,
        "answer_model": settings.MODEL_NAME,
        "judge_model": settings.JUDGE_MODEL,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("questions", nargs="?", default="eval/questions.example.json")
    parser.add_argument("--out", default="eval/answer_results.json")
    parser.add_argument("--sleep", type=float, default=3.0, help="seconds between questions (rate limits)")
    parser.add_argument("--fresh", action="store_true", help="ignore saved progress and start over")
    args = parser.parse_args()

    with open(args.questions, encoding="utf-8") as f:
        data = json.load(f)

    rows = []
    if not args.fresh and os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as f:
            saved = json.load(f)
        if saved.get("partial") or len(saved.get("rows", [])) < len(data["questions"]):
            rows = saved.get("rows", [])
            if rows:
                print(f"Resuming: {len(rows)} of {len(data['questions'])} questions already done")
    done = {r["question"] for r in rows}

    def save(partial: bool):
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"partial": partial, "summary": summarise(rows), "rows": rows}, f, indent=2)

    try:
        for item in data["questions"]:
            if item["question"] in done:
                continue
            row = evaluate_one(data["workspace_id"], item)
            rows.append(row)
            save(partial=True)
            if row["unanswerable"]:
                print(f"{'REJECTED' if row['rejected'] else 'ANSWERED'}  {row['question']}")
            else:
                print(f"faith={row['faithfulness']} rel={row['relevance']} "
                      f"cite_p={row['citation_precision']}  {row['question']}")
            time.sleep(args.sleep)
    except DailyLimitReached as exc:
        print(f"\nGroq daily token limit reached; progress saved ({len(rows)} questions).")
        print("Run the same command later (or tomorrow) to continue where it stopped.")
        print(f"Details: {str(exc)[:200]}")
        return

    save(partial=False)
    print("\n" + json.dumps(summarise(rows), indent=2))


if __name__ == "__main__":
    main()
