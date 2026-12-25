import logging
import math
import re
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from hashlib import blake2s
from threading import Lock
from typing import Any, Protocol

from atlasrag.config import Settings

DIMENSIONS = 384
TERMS = re.compile(r"[^\W_]+", flags=re.UNICODE)
logger = logging.getLogger("atlasrag")


class EmbeddingFailure(ValueError):
    pass


@contextmanager
def model_slot(lock: Lock, seconds: float) -> Iterator[None]:
    if not lock.acquire(timeout=seconds):
        raise EmbeddingFailure("The configured model is busy")
    try:
        yield
    finally:
        lock.release()


class Embedder(Protocol):
    model: str
    dimensions: int
    normalized: bool

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def validate_vector(vector: Iterable[float], dimensions: int = DIMENSIONS) -> list[float]:
    values = [float(value) for value in vector]
    if (
        len(values) != dimensions
        or not all(math.isfinite(value) for value in values)
        or not math.isclose(math.hypot(*values), 1.0, rel_tol=1e-4)
    ):
        raise EmbeddingFailure("Expected a finite unit vector of the configured dimensions")
    return values


class HashingEmbedder:
    model = "atlasrag/term-hash:v1"
    dimensions = DIMENSIONS
    normalized = True

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        terms = TERMS.findall(text.casefold()) or ["<empty>"]
        for term in terms:
            index = int.from_bytes(blake2s(term.encode(), digest_size=4).digest(), "big")
            vector[index % self.dimensions] += 1.0
        norm = math.hypot(*vector)
        return [value / norm for value in vector]


class SentenceTransformerEmbedder:
    dimensions = DIMENSIONS
    normalized = True

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = f"{settings.embedding_model_id}@{settings.embedding_revision}"
        self._encoder: Any = None
        self._lock = Lock()

    def _encode(self, texts: Sequence[str], *, prompt: str) -> list[list[float]]:
        with model_slot(self._lock, self.settings.model_lock_timeout_seconds):
            try:
                if self._encoder is None:
                    from sentence_transformers import SentenceTransformer

                    encoder = SentenceTransformer(
                        self.settings.embedding_model_id,
                        revision=self.settings.embedding_revision,
                        device=None
                        if self.settings.embedding_device == "auto"
                        else self.settings.embedding_device,
                        local_files_only=True,
                        trust_remote_code=False,
                        model_kwargs={"use_safetensors": True},
                    )
                    if encoder.get_sentence_embedding_dimension() != self.dimensions:
                        raise EmbeddingFailure("Embedding model dimension does not match pgvector")
                    self._encoder = encoder
                vectors = self._encoder.encode(
                    list(texts),
                    prompt=prompt,
                    batch_size=self.settings.embedding_batch_size,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
                return [validate_vector(vector) for vector in vectors]
            except EmbeddingFailure:
                raise
            except Exception as exc:
                raise EmbeddingFailure("The configured local model is unavailable") from exc

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode(texts, prompt="passage: ")

    def embed_query(self, text: str) -> list[float]:
        return self._encode([text], prompt="query: ")[0]


def make_embedder(settings: Settings) -> Embedder:
    provider: Embedder = (
        HashingEmbedder()
        if settings.embedding_provider == "hashing"
        else SentenceTransformerEmbedder(settings)
    )
    logger.info(
        "embedding_configured",
        extra={
            "model": provider.model,
            "dimensions": provider.dimensions,
        },
    )
    return provider
