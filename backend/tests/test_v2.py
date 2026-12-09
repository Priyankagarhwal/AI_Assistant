"""v2 features: hybrid retrieval, reranking, conversations + memory, streaming,
citation validation and the feedback -> verified-answer loop."""

import json

from app.config.settings import settings
from app.rag import bm25, reranker
from app.rag import chat as rag_chat
from app.rag.retriever import retrieve, retrieve_detailed
from tests.conftest import upload

PAGES = [
    "Photosynthesis converts sunlight water and carbon dioxide into glucose and oxygen inside chloroplasts.",
    "Mitochondria are the powerhouse of the cell and produce ATP through cellular respiration.",
]
CODES = [
    "The course CSPC31 Operating Systems carries four credits and is taught in semester five.",
    "Students must maintain seventy five percent attendance to sit in the end semester examination.",
]


def ask(client, ws, question, **extra):
    r = client.post("/chat/", json={"workspace_id": ws, "question": question, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def parse_sse(text):
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


# ---------- retrieval ----------

def test_bm25_finds_exact_codes(client, workspace):
    upload(client, workspace, CODES)
    hits = bm25.search(workspace, "how many credits for CSPC31", k=5)
    assert hits and hits[0][0].metadata["page"] == 1


def test_bm25_never_returns_chunks_without_query_terms(client, workspace):
    upload(client, workspace, CODES)
    assert bm25.search(workspace, "football world cup", k=5) == []


def test_hybrid_records_both_retrievers(client, workspace):
    upload(client, workspace, PAGES)
    result = retrieve_detailed(workspace, "mitochondria ATP", mode="hybrid")
    top = result.chunks[0]
    assert top.doc.metadata["page"] == 2
    assert top.dense_rank == 1 and top.bm25_rank == 1
    assert "bm25_ms" in result.timings and "dense_ms" in result.timings


def test_dense_mode_skips_bm25(client, workspace):
    upload(client, workspace, PAGES)
    result = retrieve_detailed(workspace, "mitochondria ATP", mode="dense")
    assert "bm25_ms" not in result.timings
    assert result.chunks[0].bm25_rank is None


def test_bm25_index_is_invalidated_on_upload(client, workspace):
    upload(client, workspace, PAGES)
    assert bm25.search(workspace, "CSPC31", k=5) == []
    upload(client, workspace, CODES, filename="codes.pdf")
    assert bm25.search(workspace, "CSPC31", k=5)


def test_near_duplicate_chunks_are_dropped(client, workspace):
    upload(client, workspace, [PAGES[1], PAGES[1]])
    assert len(retrieve(workspace, "mitochondria ATP")) == 1


def test_reranker_reorders_and_filters(client, workspace, monkeypatch):
    upload(client, workspace, PAGES)

    def fake_rerank(query, passages, model_name=None):
        return [0.9 if "chloroplasts" in p else 0.01 for p in passages]

    monkeypatch.setattr(reranker, "rerank_scores", fake_rerank)
    result = retrieve_detailed(workspace, "cell energy oxygen", use_reranker=True, min_score=0.0, min_rerank_score=0.05)
    assert result.reranked
    assert [c.doc.metadata["page"] for c in result.chunks] == [1]  # page 2 fell below MIN_RERANK_SCORE
    assert result.chunks[0].rerank_score == 0.9


# ---------- conversations + memory ----------

def test_first_message_creates_titled_conversation(client, workspace):
    upload(client, workspace, PAGES)
    body = ask(client, workspace, "What do mitochondria produce?")
    assert body["conversation_id"] and body["title"] == "Test Title"
    convs = client.get("/conversations/", params={"workspace_id": workspace}).json()
    assert [c["conversation_id"] for c in convs] == [body["conversation_id"]]


def test_follow_up_uses_server_side_history(client, workspace, fake_llm):
    upload(client, workspace, PAGES)
    cid = ask(client, workspace, "Tell me about mitochondria")["conversation_id"]
    body = ask(client, workspace, "What do they produce?", conversation_id=cid)
    assert body["standalone_question"].startswith("standalone:")
    rewrite_inputs = [u for s, u in fake_llm.calls if s == rag_chat.REWRITE_SYSTEM_PROMPT]
    assert "Tell me about mitochondria" in rewrite_inputs[-1]
    detail = client.get(f"/conversations/{cid}").json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]


def test_old_turns_are_folded_into_memory(client, workspace, monkeypatch):
    monkeypatch.setattr(settings, "MAX_HISTORY_TURNS", 1)
    monkeypatch.setattr(settings, "MEMORY_SUMMARY_EVERY", 2)
    upload(client, workspace, PAGES)
    cid = ask(client, workspace, "photosynthesis")["conversation_id"]
    for q in ["mitochondria", "glucose", "ATP"]:
        ask(client, workspace, q, conversation_id=cid)
    detail = client.get(f"/conversations/{cid}").json()
    assert detail["memory_summary"].startswith("memory:")


def test_conversation_from_other_workspace_is_rejected(client, workspace):
    upload(client, workspace, PAGES)
    cid = ask(client, workspace, "photosynthesis")["conversation_id"]
    other = client.post("/workspace/", json={"name": "Other"}).json()["workspace_id"]
    try:
        r = client.post("/chat/", json={"workspace_id": other, "question": "x", "conversation_id": cid})
        assert r.status_code == 404
    finally:
        client.delete(f"/workspace/{other}")


def test_rename_and_delete_conversation(client, workspace):
    upload(client, workspace, PAGES)
    cid = ask(client, workspace, "photosynthesis")["conversation_id"]
    assert client.patch(f"/conversations/{cid}", json={"title": "Bio notes"}).json()["title"] == "Bio notes"
    assert client.delete(f"/conversations/{cid}").status_code == 200
    assert client.get(f"/conversations/{cid}").status_code == 404
    assert client.get(f"/chat/history/{workspace}").json() == []


def test_regenerate_replaces_last_answer(client, workspace):
    upload(client, workspace, PAGES)
    cid = ask(client, workspace, "photosynthesis")["conversation_id"]
    ask(client, workspace, "photosynthesis", conversation_id=cid, regenerate=True)
    assert len(client.get(f"/conversations/{cid}").json()["messages"]) == 2


# ---------- citations ----------

def test_invalid_citations_are_removed(client, workspace, fake_llm, monkeypatch):
    upload(client, workspace, PAGES)
    original = fake_llm.__class__.__call__

    def answer_with_bad_citation(self, system, user):
        if system == rag_chat.ANSWER_SYSTEM_PROMPT:
            self.calls.append((system, user))
            return "They make ATP [1][9]."
        return original(self, system, user)

    monkeypatch.setattr(fake_llm.__class__, "__call__", answer_with_bad_citation)
    body = ask(client, workspace, "What do mitochondria produce?")
    assert body["answer"] == "They make ATP [1]."
    assert body["grounded"] is True
    assert [s["cited"] for s in body["sources"]][0] is True
    assert all(not s["cited"] for s in body["sources"][1:])


def test_answer_without_citations_is_flagged(client, workspace, fake_llm, monkeypatch):
    upload(client, workspace, PAGES)
    original = fake_llm.__class__.__call__

    def uncited(self, system, user):
        if system == rag_chat.ANSWER_SYSTEM_PROMPT:
            return "They make ATP."
        return original(self, system, user)

    monkeypatch.setattr(fake_llm.__class__, "__call__", uncited)
    assert ask(client, workspace, "What do mitochondria produce?")["grounded"] is False


# ---------- streaming ----------

def test_stream_sends_meta_tokens_done_and_saves(client, workspace):
    upload(client, workspace, PAGES)
    r = client.post("/chat/stream", json={"workspace_id": workspace, "question": "What do mitochondria produce?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(r.text)
    kinds = [e for e, _ in events]
    assert kinds[0] == "meta" and kinds[-1] == "done" and kinds.count("token") > 1
    streamed = "".join(d["t"] for e, d in events if e == "token")
    done = events[-1][1]
    assert streamed == done["answer"] == "Answer based on context [1]"
    assert "first_token_ms" in done["timings"]
    cid = done["conversation_id"]
    assert len(client.get(f"/conversations/{cid}").json()["messages"]) == 2


def test_stream_unknown_workspace_is_404(client):
    r = client.post("/chat/stream", json={"workspace_id": "nope", "question": "hi"})
    assert r.status_code == 404


# ---------- feedback loop ----------

def test_thumbs_up_answer_is_reused_from_cache(client, workspace, fake_llm):
    upload(client, workspace, PAGES)
    first = ask(client, workspace, "What do mitochondria produce?")
    fb = client.post(f"/messages/{first['message_id']}/feedback", json={"value": 1}).json()
    assert fb["added_to_verified_answers"] is True

    answer_calls = lambda: sum(1 for s, _ in fake_llm.calls if s == rag_chat.ANSWER_SYSTEM_PROMPT)
    before = answer_calls()
    second = ask(client, workspace, "What do mitochondria produce?")
    assert second["cached"] is True and second["answer"] == first["answer"]
    assert answer_calls() == before  # no LLM call for the answer


def test_thumbs_down_removes_from_cache_and_is_exported(client, workspace):
    upload(client, workspace, PAGES)
    first = ask(client, workspace, "What do mitochondria produce?")
    client.post(f"/messages/{first['message_id']}/feedback", json={"value": 1})
    client.post(f"/messages/{first['message_id']}/feedback", json={"value": -1, "comment": "wrong page"})
    assert ask(client, workspace, "What do mitochondria produce?")["cached"] is False
    exported = client.get("/feedback/export", params={"workspace_id": workspace}).json()
    assert exported[0]["comment"] == "wrong page" and exported[0]["sources"][0]["page"] == 2


def test_deleting_cited_document_invalidates_cached_answers(client, workspace):
    doc_id = upload(client, workspace, PAGES).json()["document_id"]
    first = ask(client, workspace, "What do mitochondria produce?")
    client.post(f"/messages/{first['message_id']}/feedback", json={"value": 1})
    client.delete(f"/documents/{doc_id}")
    upload(client, workspace, PAGES)
    assert ask(client, workspace, "What do mitochondria produce?")["cached"] is False


def test_dashboard_reports_quality_metrics(client, workspace):
    upload(client, workspace, PAGES)
    msg = ask(client, workspace, "What do mitochondria produce?")["message_id"]
    client.post(f"/messages/{msg}/feedback", json={"value": -1})
    d = client.get("/dashboard/").json()
    assert d["total_chats"] >= 1 and d["thumbs_down"] >= 1 and d["avg_latency_ms"] is not None


def test_alternative_citation_brackets_are_normalised():
    clean, cited = rag_chat.validate_citations("Students need 75% attendance【1】 and【2†source】.【9】", 2)
    assert clean == "Students need 75% attendance[1] and[2]." and cited == {1, 2}


def test_reranker_without_cut_only_reorders(client, workspace, monkeypatch):
    upload(client, workspace, PAGES)
    monkeypatch.setattr(reranker, "rerank_scores", lambda q, ps, m=None: [0.9 if "chloroplasts" in p else 0.01 for p in ps])
    result = retrieve_detailed(workspace, "cell energy oxygen", use_reranker=True, min_score=0.0, min_rerank_score=0.0)
    assert [c.doc.metadata["page"] for c in result.chunks] == [1, 2]


def test_off_topic_gate_applies_before_reranking(client, workspace, monkeypatch):
    upload(client, workspace, PAGES)
    called = []
    monkeypatch.setattr(reranker, "rerank_scores", lambda q, ps, m=None: called.append(1) or [0.9] * len(ps))
    assert retrieve_detailed(workspace, "football world cup", use_reranker=True, min_rerank_score=0.0).chunks == []
    assert called == []  # no reranker work for questions that are clearly off-topic
