# 🧠 KnowledgeHub AI

A full-stack **Retrieval-Augmented Generation (RAG)** assistant: upload PDFs into workspaces and chat with them like ChatGPT, with **streamed answers grounded only in your documents and cited down to the file and page**. Built for real use at college: academic ordinances, exam notices, syllabi, hostel rules, placement material.

---

## ✨ Features

### Retrieval quality
- 🔀 **Hybrid search**: dense vectors (BGE-small) **+ BM25 keywords**, merged with **Reciprocal Rank Fusion**, so exact course codes, roll numbers and names are found as well as paraphrases
- 🎯 **Cross-encoder reranking** of the fused candidates, used to *reorder only*: on our eval set it lifted Recall@5 from 0.859 to 0.910, while a score cut-off dropped relevant chunks, so the data decided against the cut-off
- 🧹 **Near-duplicate removal**, so the LLM gets 5 *different* passages
- 🚫 **Relevance gate** calibrated on the eval set, plus a grounded prompt: off-topic questions get "not found" instead of a guess
- 📏 **Evaluation harness** that compares `dense`, `hybrid`, `dense+rerank`, `hybrid+rerank` on Hit@k, MRR, Recall@k, nDCG@k, rejection rate and latency, plus **LLM-judged faithfulness, answer relevance and citation precision**

### Chat experience
- 💬 **Conversations** like ChatGPT: threads stored on the server, auto-titled, rename/delete, history survives a refresh
- ⚡ **Token streaming** over Server-Sent Events, with **Stop** (partial answer kept) and **Regenerate**
- 🧠 **Conversation memory**: recent turns go verbatim to the query rewriter, older turns are folded into a rolling summary, so long chats keep context without the prompt growing
- 🔗 **Clickable citation chips** `[1]` that highlight the source card (file, page, snippet, rerank/cosine/BM25 scores)
- ✅ **Citation validation**: citations to passages that don't exist are stripped; answers with no citation are flagged "verify this answer"
- 🌐 Answers in the language of the question (English, Hindi, Hinglish)

### Learns from feedback
- 👍 **Verified answers**: a thumbs-up stores the answer; a near-identical later question (cosine ≥ 0.92) is answered instantly from it with the same citations
- 👎 thumbs-down (with optional comment) removes it and exports it as an eval case (`/feedback/export`)
- Deleting a document removes every cached answer that cited it, so stale answers are never served
- The model is not retrained; the *system* improves from usage

### Engineering
- 📁 Workspaces isolated by metadata filters; deletes are consistent across SQLite, Chroma, BM25 index, answer cache and files
- 📄 PDF ingestion with per-page **OCR fallback** for scanned pages
- 🛡️ Safe uploads (signature check, size limit, server-side file names), prompt-injection guard in the system prompt
- ⏱️ Per-stage **timings** on every answer (rewrite, dense, BM25, rerank, first token, total) and a **quality dashboard** (👍/👎, uncited answers, cache hits, average latency)
- 📝 Map-reduce workspace summaries that cover every chunk
- ✅ 40 offline **pytest** tests (fake embedder + fake LLM, no keys or downloads)

---

## 🏗️ Architecture

```
            ┌──────────────── React + Tailwind (Vite) ─────────────────┐
            │ Conversations · Streaming chat · Citations · Feedback     │
            │ Workspaces · Upload · History · Summary · Quality dashboard│
            └───────────────────────────┬──────────────────────────────┘
                                        │ REST + Server-Sent Events
┌───────────────────────────────────────▼────────────────────────────────────────┐
│ FastAPI                                                                        │
│                                                                                │
│ Upload:  PDF ─► pypdf (+OCR per page) ─► split per page ─► BGE embeddings      │
│          ─► Chroma {workspace_id, document_id, page}   (BM25 index rebuilt lazily)
│                                                                                │
│ Chat:    question + recent turns + memory summary ─► standalone query (LLM)    │
│          ─► verified-answer cache? ── hit ─► reuse 👍 answer                   │
│          ─► dense top-20 ┐                                                     │
│          ─► BM25  top-20 ┴► RRF ─► dedupe ─► cross-encoder rerank ─► top-5      │
│          ─► gpt-oss-120b (Groq), streamed ─► citation validation ─► save        │
│                                                                                │
│ SQLite: workspaces · documents · conversations · messages (sources, timings,   │
│         feedback)          Chroma: chunks · verified answers                   │
└────────────────────────────────────────────────────────────────────────────────┘
```

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Backend | FastAPI, SQLAlchemy, SQLite, Pydantic Settings |
| RAG | LangChain (text splitter, Chroma + Groq integrations), ChromaDB, `BAAI/bge-small-en-v1.5` embeddings, `rank-bm25`, cross-encoder reranker (sentence-transformers) |
| LLM | `openai/gpt-oss-120b` via Groq API (any Groq chat model can be set with `MODEL_NAME`) |
| PDF | pypdf, pytesseract + pdf2image (OCR) |
| Frontend | React 19, Vite, React Router, Tailwind CSS v4 (+typography), react-markdown, Axios, fetch streaming |
| Testing | pytest, FastAPI TestClient |

---

## 🚀 Getting Started

### Prerequisites
- Python 3.10+ and Node.js 20+
- A free [Groq API key](https://console.groq.com)
- *(Optional, for scanned PDFs)* [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) and [Poppler](https://github.com/oschwartz10612/poppler-windows/releases). Put them on `PATH` or set `TESSERACT_CMD` / `POPPLER_PATH` in `.env`.

### Backend
```bash
cd backend
python -m venv venv
venv\Scripts\activate            # Windows  (source venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env           # then set GROQ_API_KEY   (cp on macOS/Linux)
uvicorn app.main:app --reload
```
API: `http://127.0.0.1:8000` · interactive docs: `http://127.0.0.1:8000/docs`

### Frontend
```bash
cd frontend
npm install
npm run dev                      # http://localhost:5173
```
Set `VITE_API_URL` in `frontend/.env` if the backend is not on `http://127.0.0.1:8000`.

### Tests
```bash
cd backend
pytest -q
```

---

## 📡 API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Health check |
| GET / POST | `/workspace/` | List / create workspaces `{name, description}` |
| DELETE | `/workspace/{workspace_id}` | Delete workspace + documents, vectors, conversations |
| POST | `/upload/pdf` | Upload a PDF (multipart: `workspace_id`, `file`) |
| GET | `/documents/{workspace_id}` | List documents |
| DELETE | `/documents/{document_id}` | Delete a document + vectors, file and cached answers citing it |
| POST | `/chat/` | Ask `{workspace_id, question, conversation_id?, regenerate?}` → answer, sources, timings |
| POST | `/chat/stream` | Same, streamed as SSE events `meta` → `token`… → `done` (or `error`) |
| GET / POST | `/conversations/` | List (`?workspace_id=`) / create conversations |
| GET / PATCH / DELETE | `/conversations/{id}` | Messages + memory / rename / delete |
| POST | `/messages/{message_id}/feedback` | `{value: 1 \| -1 \| 0, comment?}`; 👍 adds to verified answers |
| GET | `/feedback/export?workspace_id=` | Thumbs-down answers as eval cases |
| GET | `/chat/history/{workspace_id}` | Flat Q/A history across conversations |
| POST | `/summary/` | Map-reduce summary of a workspace |
| GET | `/dashboard/` | Counts + quality metrics |

Errors use standard HTTP status codes (`404` not found, `413` too large, `415` not a PDF, `422` no extractable text, `502/503` LLM unavailable) with a `detail` message.

---

## 📏 Evaluation

Label a question set once (question → file + page(s) holding the answer; `filename: null` for questions that must be rejected), see `backend/eval/questions.example.json`.

**Retrieval** (no LLM calls, free):
```bash
cd backend
python -m eval.eval_retrieval eval/questions.json --out eval/retrieval.json
```
Prints one row per configuration (`dense`, `hybrid`, weighted hybrid, with/without reranker and its cut-off, optionally `hybrid+bge-rerank`) with Hit@k, MRR, Recall@k, nDCG@k, rejected unanswerable questions and mean latency, plus a **calibration** of `MIN_RELEVANCE_SCORE` from the score gap between answerable and off-topic questions, so every design choice is backed by a number.

**Answers** (LLM-as-judge):
```bash
python -m eval.eval_answers eval/questions.json --out eval/answers.json
```
Reports faithfulness, answer relevance, correctness (if `reference_answer` is given), citation precision, grounded rate and rejection of unanswerable questions. Scores from a same-family judge are biased, so use them to compare configurations and spot-check by hand.

Thumbs-down answers from real users (`/feedback/export`) are the best additions to this set.
After changing chunking or the embedding model, rebuild the index with `python -m scripts.reindex`.

---

## 🔄 Upgrading from v1.x

The default embedding model changed (MiniLM → BGE-small), so rebuild the index once: `python -m scripts.reindex`. New tables are created automatically; v1 chat history (`chat_history` table) is not migrated.

---

## 🗺️ Roadmap

- Background ingestion jobs with progress, and DOCX / PPTX / TXT / web-page sources
- Table-aware PDF parsing and heading-aware chunking
- Login with roles (admins upload official documents, students ask) and a "search all workspaces" mode
- PDF viewer that opens at the cited page
- Docker Compose + hosted demo

## ⚠️ Known limitations

- No authentication yet: intended for local / single-user use.
- Ingestion runs inside the upload request; very large or OCR-heavy PDFs take a while.
- OCR quality depends on scan quality; handwriting is poorly supported.
- Only PDF input is supported.

---

## 👩‍💻 Author

**Priyanka Garhwal** — B.Tech Computer Engineering, NIT Kurukshetra
[GitHub](https://github.com/Priyankagarhwal) · [LinkedIn](https://www.linkedin.com/in/priyankagarhwal/)

## 📜 License

[MIT](LICENSE)
