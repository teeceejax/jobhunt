"""Deterministic, dependency-free text embeddings (hashed feature vector).

A signed feature-hashing bag of unigrams and bigrams, L2-normalized. It measures
word and skill overlap, not meaning. ``Embedder`` is the seam for plugging in a real
model: keep ``EMBEDDING_DIM`` and the ``vector(N)`` columns in step.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

EMBEDDING_DIM = 512  # must match vector(N) in sql/schema.sql

_STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "has",
    "have",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "was",
    "we",
    "were",
    "will",
    "with",
    "you",
    "your",
    "about",
    "our",
    "their",
    "they",
    "not",
    "can",
    "do",
    "does",
    "if",
    "then",
    "than",
    "so",
    "but",
    "when",
    "what",
    "who",
    "how",
    "all",
    "any",
    "each",
    "more",
    "most",
    "other",
    "some",
    "such",
    "no",
    "only",
    "own",
    "same",
    "too",
    "very",
    "just",
    "also",
    "up",
    "out",
    "into",
    "over",
    "under",
    "again",
    "further",
    "during",
    "before",
    "after",
    "above",
    "below",
    "between",
    "through",
    "while",
    "because",
    "since",
    "where",
    "which",
}
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#.-]*")


def _tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    tokens = _TOKEN_RE.findall(text)
    return [t for t in tokens if t not in _STOPWORDS and len(t) > 1]


def _ngrams(tokens: list[str]) -> list[str]:
    grams = list(tokens)
    grams += [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
    return grams


def _signed_hash(token: str) -> tuple[int, float]:
    """Return (bucket_index, sign) using blake2b so it's stable across runs."""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    # First 8 bytes -> bucket, next bit -> sign
    bucket = int.from_bytes(digest[:4], "big")
    sign = 1.0 if (digest[4] & 0x01) else -1.0
    return bucket, sign


class Embedder:
    def __init__(self, dim: int = EMBEDDING_DIM):
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        tokens = _ngrams(_tokenize(text))
        if not tokens:
            return [0.0] * self.dim

        counts = Counter(tokens)
        vec = [0.0] * self.dim
        for token, count in counts.items():
            bucket, sign = _signed_hash(token)
            vec[bucket % self.dim] += sign * math.sqrt(count)  # sublinear tf

        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_db(self, text: str) -> str:
        """Return a pgvector literal string for embedding."""
        vals = ",".join(f"{v:.6f}" for v in self.embed(text))
        return f"[{vals}]"

    @staticmethod
    def cosine(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))


def embed_job_text(job: dict) -> str:
    """Compose the text we embed for a job (title weighted, tags, description)."""
    parts = [job["title"] or "", job["title"] or ""]  # title twice = higher weight
    parts += job.get("tags") or []
    parts += [job.get("department") or "", job.get("seniority") or ""]
    parts += [job.get("description_text") or ""][:1]
    return " ".join(p for p in parts if p)


def embed_profile_text(profile: dict) -> str:
    # Skills carry the weight; titles are only a light hint.
    parts = [profile.get("headline") or ""]
    parts += (profile.get("skills") or []) * 3
    parts += profile.get("target_titles") or []
    return " ".join(p for p in parts if p)
