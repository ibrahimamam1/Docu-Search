import hashlib
import math
import re
from abc import ABC, abstractmethod
from functools import lru_cache

import anyio

from app.core.config import get_settings

settings = get_settings()

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingProvider(ABC):
    """Provider-agnostic interface for batch text embedding."""

    @abstractmethod
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts into fixed-dimension normalized vectors."""

    async def embed_query(self, query: str) -> list[float]:
        """Embed a single search query."""
        vectors = await self.embed_texts([query])
        return vectors[0]


class LocalHashEmbeddingProvider(EmbeddingProvider):
    """Zero-download deterministic feature-hashing embedder for fast tests and offline dev."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = _TOKEN_RE.findall(text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        # Project unigrams and bigrams into fixed-dimension L2-normalized space.
        features = list(tokens) + [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign

        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


class FastEmbedProvider(EmbeddingProvider):
    """Free local ONNX embedding provider using fastembed (no GPU or API key required)."""

    def __init__(self, model_name: str) -> None:
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=model_name)

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        return [vec.tolist() for vec in self._model.embed(texts)]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await anyio.to_thread.run_sync(self._embed_sync, texts)


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    """Return the configured embedding provider singleton."""
    if settings.EMBEDDING_PROVIDER == "local-hash":
        return LocalHashEmbeddingProvider(dim=settings.EMBEDDING_DIM)
    return FastEmbedProvider(model_name=settings.EMBEDDING_MODEL)
