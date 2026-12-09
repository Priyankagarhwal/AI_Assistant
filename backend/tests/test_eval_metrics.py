import math

from eval.metrics import (
    citation_precision, hit_at_k, ndcg_at_k, recall_at_k, reciprocal_rank, relevant_set,
)

REL = {("a.pdf", 2), ("a.pdf", 3)}


def test_relevant_set_supports_page_and_pages():
    assert relevant_set({"filename": "a.pdf", "page": 2}) == {("a.pdf", 2)}
    assert relevant_set({"filename": "a.pdf", "pages": [2, 3]}) == REL
    assert relevant_set({"filename": None, "page": None}) == set()


def test_rank_metrics():
    ranked = [("a.pdf", 9), ("a.pdf", 3), ("a.pdf", 3), ("a.pdf", 2)]
    assert hit_at_k(ranked, REL) == 1.0
    assert reciprocal_rank(ranked, REL) == 0.5
    assert recall_at_k(ranked, REL) == 1.0
    expected = (1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3))
    assert abs(ndcg_at_k(ranked, REL) - expected) < 1e-9
    assert hit_at_k([("b.pdf", 2)], REL) == 0.0 and ndcg_at_k([], REL) == 0.0


def test_citation_precision():
    assert citation_precision([("a.pdf", 2), ("a.pdf", 7)], REL) == 0.5
    assert citation_precision([], REL) is None


def test_eval_retrieval_runs_end_to_end(client, workspace):
    from eval.eval_retrieval import CONFIGS, run_config
    from tests.conftest import upload

    upload(client, workspace, ["Photosynthesis makes glucose in chloroplasts.", "Mitochondria produce ATP."])
    questions = [
        {"question": "What do mitochondria produce?", "filename": "doc.pdf", "page": 2},
        {"question": "Who won the football world cup?", "filename": None, "page": None},
    ]
    r = run_config(workspace, questions, 5, CONFIGS["hybrid"], verbose=False)
    assert r["hit@5"] == 1.0 and r["mrr"] == 1.0 and r["rejected_unanswerable"] == "1/1"


def test_calibration_suggests_threshold_between_groups(client, workspace):
    from eval.eval_retrieval import CONFIGS, calibrate, run_config
    from tests.conftest import upload

    upload(client, workspace, ["Photosynthesis makes glucose in chloroplasts.", "Mitochondria produce ATP."])
    qs = [
        {"question": "mitochondria produce ATP", "filename": "doc.pdf", "page": 2},
        {"question": "football world cup winner", "filename": None, "page": None},
    ]
    cal = calibrate(workspace, qs)
    assert cal["highest_unanswerable"] < cal["suggested_min_relevance_score"] < cal["lowest_answerable"]
    assert run_config(workspace, qs, 5, CONFIGS["hybrid-dense2x"], verbose=False)["hit@5"] == 1.0


def test_eval_answers_saves_and_resumes(client, workspace, tmp_path, monkeypatch):
    import json as _json
    import sys

    from eval import eval_answers
    from tests.conftest import upload

    upload(client, workspace, ["Photosynthesis makes glucose in chloroplasts.", "Mitochondria produce ATP."])
    qfile, out = tmp_path / "q.json", tmp_path / "out.json"
    qfile.write_text(_json.dumps({"workspace_id": workspace, "questions": [
        {"question": "What do mitochondria produce?", "filename": "doc.pdf", "page": 2},
        {"question": "Who won the football world cup?", "filename": None, "page": None},
    ]}))
    monkeypatch.setattr(eval_answers, "_judge_invoke", lambda s, u: '{"faithfulness": 1, "relevance": 1, "correctness": null, "reason": "ok"}')

    calls = {"n": 0}
    real = eval_answers.evaluate_one

    def flaky(ws, item):
        calls["n"] += 1
        if calls["n"] == 2:
            raise eval_answers.DailyLimitReached("Rate limit reached on tokens per day (TPD)")
        return real(ws, item)

    monkeypatch.setattr(eval_answers, "evaluate_one", flaky)
    monkeypatch.setattr(sys, "argv", ["x", str(qfile), "--out", str(out), "--sleep", "0"])
    eval_answers.main()
    first = _json.loads(out.read_text())
    assert first["partial"] is True and len(first["rows"]) == 1

    eval_answers.main()  # resumes and finishes
    final = _json.loads(out.read_text())
    assert final["partial"] is False and len(final["rows"]) == 2
    assert final["summary"]["unanswerable_rejected"] == "1/1" and final["summary"]["faithfulness"] == 1
