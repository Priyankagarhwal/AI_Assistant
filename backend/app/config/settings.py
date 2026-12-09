from functools import lru_cache
from typing import List, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration. Every value can be overridden in backend/.env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "KnowledgeHub AI"
    APP_VERSION: str = "2.0.0"
    APP_DESCRIPTION: str = "RAG-based question answering over workspaces of PDF documents"

    # LLM (Groq)
    GROQ_API_KEY: str = ""
    # Groq retired Llama 3.3 70B; gpt-oss-120b is its strongest general model with a 131k context.
    MODEL_NAME: str = "openai/gpt-oss-120b"
    LLM_TEMPERATURE: float = 0.0
    # gpt-oss models "think" before answering. "low" cut answer time a lot with no loss
    # on our eval; use "medium"/"high" for harder reasoning. Ignored by other models.
    LLM_REASONING_EFFORT: str = "low"
    # Model used by eval/eval_answers.py to grade answers. A different model has its own
    # Groq quota and reduces self-preference bias.
    JUDGE_MODEL: str = "openai/gpt-oss-20b"

    # Embeddings / vector store
    # BGE-small: same 384-dim size as MiniLM but clearly better on retrieval benchmarks.
    # BGE expects this instruction in front of *queries* (not passages).
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_QUERY_PREFIX: str = "Represent this sentence for searching relevant passages: "
    CHROMA_DB_PATH: str = "storage/chroma"
    CHROMA_COLLECTION: str = "knowledgehub"

    # Relational DB + file storage
    DATABASE_URL: str = "sqlite:///knowledgehub.db"
    UPLOAD_DIR: str = "uploads"
    MAX_UPLOAD_MB: int = 25

    # Chunking
    CHUNK_SIZE: int = 1000
    CHUNK_OVERLAP: int = 200

    # Retrieval
    # "hybrid" = dense vectors + BM25 keywords fused with Reciprocal Rank Fusion;
    # "dense" = vectors only (the v1 behaviour, kept for comparison in eval).
    RETRIEVAL_MODE: str = "hybrid"
    RETRIEVAL_CANDIDATES: int = 20  # candidates fetched per retriever before fusion
    RETRIEVAL_K: int = 5  # chunks finally given to the LLM
    RRF_K: int = 60  # standard RRF constant
    DENSE_RRF_WEIGHT: float = 1.0  # weighted RRF: how much each retriever's rank counts
    BM25_RRF_WEIGHT: float = 1.0
    # Questions whose best dense cosine score is below this are treated as off-topic and
    # answered "not found" without an LLM call. Calibrated on our eval set (BGE scores are
    # compressed upwards): lowest answerable 0.497, but one off-topic question reached
    # 0.799, so scores alone cannot separate them; this only drops clearly unrelated
    # questions and the grounded prompt rejects the rest (5/5 in eval).
    MIN_RELEVANCE_SCORE: float = 0.45
    # Near-duplicate chunks (token Jaccard >= this) are dropped so the LLM sees variety.
    DEDUP_JACCARD: float = 0.85

    # Cross-encoder reranker: re-scores (question, chunk) pairs jointly. On our eval it
    # raised Recall@5 from 0.859 (hybrid) to 0.910 and Hit@5 to 1.0, which matters most
    # for RAG because the LLM reads all k chunks. Its score cut-off, however, dropped
    # relevant chunks (Hit@5 0.914), so chunks are only reordered, never dropped (0.0).
    ENABLE_RERANKER: bool = True
    RERANKER_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    MIN_RERANK_SCORE: float = 0.0  # sigmoid probability; chunks below it are dropped

    # Load the embedding model and reranker in the background at startup, so the first
    # question doesn't pay the model-loading cost (10+ s on CPU).
    WARMUP_MODELS: bool = True

    # Conversation memory
    MAX_HISTORY_TURNS: int = 4  # recent turns sent verbatim to the query rewriter
    # Older turns are folded into a rolling summary once this many are unsummarised.
    MEMORY_SUMMARY_EVERY: int = 4

    # Verified-answer cache, fed by thumbs-up feedback.
    ENABLE_ANSWER_CACHE: bool = True
    ANSWER_CACHE_MIN_SCORE: float = 0.92

    # Summary (map-reduce): max characters of chunk text per LLM call.
    SUMMARY_BATCH_CHARS: int = 12000

    # OCR for scanned pages (optional). Leave paths empty to use tesseract/poppler from PATH.
    ENABLE_OCR: bool = True
    TESSERACT_CMD: Optional[str] = None
    POPPLER_PATH: Optional[str] = None

    # Comma-separated list of allowed frontend origins.
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
