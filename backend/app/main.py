import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import router
from app.config.settings import settings
from app.core.logger import logger
from app.database.database import engine
from app.database.models import Base


def _warm_up_models() -> None:
    try:
        from app.embeddings.embedding_model import get_embedding_model

        get_embedding_model().embed_query("warm up")
        if settings.ENABLE_RERANKER:
            from app.rag.reranker import rerank_scores

            rerank_scores("warm up", ["warm up"])
        logger.info("Embedding model%s loaded", " and reranker" if settings.ENABLE_RERANKER else "")
    except Exception as exc:  # the first request will load (and report) it instead
        logger.warning("Model warm-up failed: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    if settings.WARMUP_MODELS:
        threading.Thread(target=_warm_up_models, daemon=True).start()
    logger.info("KnowledgeHub AI backend started (db=%s)", engine.url)
    yield
    logger.info("KnowledgeHub AI backend stopped")


app = FastAPI(
    title=settings.APP_NAME,
    description=settings.APP_DESCRIPTION,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

# Browsers reject allow_origins=["*"] together with credentials, so origins are explicit.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
