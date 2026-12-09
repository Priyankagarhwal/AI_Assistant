from functools import lru_cache
from typing import List

from langchain_core.embeddings import Embeddings

from app.config.settings import settings


class SentenceTransformerEmbeddings(Embeddings):
    """sentence-transformers wrapper that adds the query instruction some models need.

    BGE-style models are trained with an instruction in front of search queries but not
    in front of passages; leaving it out costs a few points of recall.
    """

    def __init__(self, model_name: str, query_prefix: str = ""):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name, device="cpu")
        self.query_prefix = query_prefix

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        # Normalised vectors -> cosine similarity, so relevance scores fall in [0, 1].
        vectors = self.model.encode(
            list(texts), batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return vectors.tolist()

    def embed_query(self, text: str) -> List[float]:
        vector = self.model.encode(
            self.query_prefix + text, normalize_embeddings=True, show_progress_bar=False
        )
        return vector.tolist()


@lru_cache
def get_embedding_model() -> Embeddings:
    """Load the model once, on first use (not at import time)."""
    prefix = settings.EMBEDDING_QUERY_PREFIX if "bge" in settings.EMBEDDING_MODEL.lower() else ""
    return SentenceTransformerEmbeddings(settings.EMBEDDING_MODEL, query_prefix=prefix)
