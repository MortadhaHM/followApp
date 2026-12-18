"""
Thin wrapper around an OpenAI-compatible API.

Using the OpenAI wire format means the provider is just configuration:
Google Gemini (default, free tier), OpenAI, Groq, Mistral, or a local Ollama
all work by changing LLM_BASE_URL / LLM_MODEL / EMBEDDING_MODEL in .env.
"""

import math
from functools import lru_cache

from fastapi import HTTPException, status

from app.core.config import settings


def ai_enabled() -> bool:
    """The assistant is optional: without an API key the rest of the app still works."""
    return bool(settings.LLM_API_KEY)


@lru_cache
def get_client():
    """Create the client once per process (lazy import keeps startup fast)."""
    if not ai_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI assistant is not configured (LLM_API_KEY is empty).",
        )
    from openai import OpenAI

    return OpenAI(api_key=settings.LLM_API_KEY, base_url=settings.LLM_BASE_URL, timeout=30, max_retries=2)


def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def embed_texts(texts: list[str]) -> list[list[float]]:
    """
    Embed a batch of texts into EMBEDDING_DIM-sized unit vectors.

    gemini-embedding-001 is trained with Matryoshka representation learning, so
    truncating its 3072-d output to the first 768 values and re-normalizing keeps
    quality while fitting pgvector's HNSW index limit (2000 dims). Doing the
    truncation here means it works the same with any provider.
    """
    if not texts:
        return []
    client = get_client()
    response = client.embeddings.create(model=settings.EMBEDDING_MODEL, input=texts)
    dim = settings.EMBEDDING_DIM
    vectors = []
    # Gemini omits index=0 on the first item (sends None), so treat None as 0.
    for item in sorted(response.data, key=lambda d: d.index if d.index is not None else 0):
        vec = list(item.embedding)
        if len(vec) < dim:
            raise ValueError(
                f"Embedding model returned {len(vec)} dims, but EMBEDDING_DIM is {dim}."
            )
        vectors.append(_normalize(vec[:dim]))
    return vectors


def to_pgvector(vec: list[float]) -> str:
    """pgvector accepts the text form '[0.1,0.2,...]' cast with ::vector."""
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"
