"""Explicit, local embedding providers and shared vector validation."""

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

MINILM_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MINILM_REVISION = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
_FAKE_TOKENS = re.compile(r"\w+|[^\w\s]")


@dataclass(frozen=True, slots=True)
class EmbeddingIdentity:
    model: str
    revision: str
    dimension: int
    content_tokens: int

    def __post_init__(self) -> None:
        if not self.model or not self.revision or self.dimension < 1 or self.content_tokens < 1:
            raise ValueError("Invalid embedding identity")


class EmbeddingProvider(Protocol):
    @property
    def identity(self) -> EmbeddingIdentity: ...

    def offsets(self, text: str) -> list[tuple[int, int]]: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def checked_vectors(
    vectors: Sequence[Sequence[float]], count: int, dimension: int,
) -> list[list[float]]:
    if len(vectors) != count:
        raise ValueError("Unexpected embedding count")
    result = []
    for row in vectors:
        if len(row) != dimension:
            raise ValueError("Unexpected embedding dimension")
        if any(isinstance(value, (bool, str, bytes)) for value in row):
            raise ValueError("Embedding values must be numeric")
        vector = [float(value) for value in row]
        norm = math.hypot(*vector)
        if not math.isfinite(norm) or not math.isclose(norm, 1, abs_tol=1e-5):
            raise ValueError("Expected a finite unit embedding")
        result.append(vector)
    return result


class FakeEmbedding:
    """Stable hashing of lexical features, for wiring tests and fixtures only."""

    identity = EmbeddingIdentity("researchpilot/test-token-hash", "1", 128, 254)

    def offsets(self, text: str) -> list[tuple[int, int]]:
        return [match.span() for match in _FAKE_TOKENS.finditer(text)]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * self.identity.dimension
            tokens = _FAKE_TOKENS.findall(text.casefold())
            if not tokens or len(self.offsets(text)) > self.identity.content_tokens:
                raise ValueError("Expected nonempty text within token capacity")
            for token in tokens:
                index = hashlib.sha256(token.encode()).digest()[0] % len(vector)
                vector[index] += 1.0
            norm = math.hypot(*vector)
            vectors.append([value / norm for value in vector])
        return vectors


class MiniLMEmbedding:
    """Pinned MiniLM, loaded exclusively from the caller's local HF cache."""

    identity = EmbeddingIdentity(MINILM_MODEL, MINILM_REVISION, 384, 254)

    def __init__(self, cache_dir: Path) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(
            MINILM_MODEL, revision=MINILM_REVISION, device="cpu",
            cache_folder=str(cache_dir), local_files_only=True, trust_remote_code=False,
            model_kwargs={"use_safetensors": True},
        )
        self._tokenizer = self._model.tokenizer
        limit = min(self._model.max_seq_length, self._tokenizer.model_max_length)
        if (
            not self._tokenizer.is_fast
            or self._model.get_sentence_embedding_dimension() != self.identity.dimension
            or limit - self._tokenizer.num_special_tokens_to_add(pair=False) != self.identity.content_tokens
        ):
            raise ValueError("Unexpected MiniLM tokenizer or embedding configuration")

    def offsets(self, text: str) -> list[tuple[int, int]]:
        return self._tokenizer(
            text, add_special_tokens=False, return_offsets_mapping=True,
            truncation=False, verbose=False,
        )["offset_mapping"]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        for text in texts:
            # Sentence Transformers strips each string before passing it to the tokenizer.
            count = len(self.offsets(text.strip()))
            if not 0 < count <= self.identity.content_tokens:
                raise ValueError("Expected nonempty text within token capacity")
        rows = self._model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
        return checked_vectors(rows, len(texts), self.identity.dimension)
