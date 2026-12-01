"""Normalization helpers shared across ATS adapters."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from bs4 import BeautifulSoup

_WS_RE = re.compile(r"\s+")
_SALARY_RE = re.compile(
    r"\$\s*([\d,]+(?:\.\d+)?)\s*([kK])?"
    r"(?:\s*(?:/\s*hrs?\b|/\s*hour\b|\s*per\s*hour\b))?"
    r"\s*(?:-|–|—|to|through)\s*"
    r"\$?\s*([\d,]+(?:\.\d+)?)\s*([kK])?"
    r"(?:\s*(?:/\s*hrs?\b|/\s*hour\b|\s*per\s*hour\b))?",
)
_HOURLY_HINT = re.compile(r"\bper\s+hour\b|/\s*hrs?\b|\bhourly\b", re.I)
_ANNUAL_HINT = re.compile(r"\bper\s+year\b|\bannually\b|\bannual\b", re.I)
_REMOTE_HINTS = (
    "remote",
    "anywhere",
    "distributed",
    "work from home",
    "work-from-home",
    "work from anywhere",
)


def clean_html(raw: Any) -> str:
    if not raw:
        return ""
    return BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)


def clean_text(raw: Any) -> str:
    return _WS_RE.sub(" ", clean_html(raw).strip())


def normalize_title(raw: Any) -> str:
    title = clean_text(raw)
    # Strip trailing location-like / dept-ish suffixes appended by some ATS feeds.
    title = re.sub(r"\s*\([^)]*\)\s*$", "", title)
    return title


def safe_url(value: Any) -> str:
    """Return the value only if it is an http(s) URL; feeds are untrusted input."""
    url = str(value or "").strip()
    return url if url.lower().startswith(("http://", "https://")) else ""


def title_hash(company_id: int, title: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "", title.lower())
    return hashlib.sha256(f"{company_id}:{normalized}".encode()).hexdigest()


def description_hash(description: str) -> str:
    return hashlib.sha256((description or "").encode()).hexdigest()


def infer_remote(title: str, location: str, workplace_type: str = "") -> bool:
    combined = f"{title} {location} {workplace_type}".lower()
    return any(h in combined for h in _REMOTE_HINTS)


def parse_salary(
    text: str, fallback: tuple = None
) -> tuple[int | None, int | None, str | None, str | None]:
    """Best-effort salary extraction from free text. Returns (min, max, currency, interval)."""
    fallback = fallback or (None, None, None, None)
    if not text:
        return fallback
    m = _SALARY_RE.search(text)
    if not m:
        return fallback

    def to_num(s: str, suffix: str) -> int | None:
        n = float(s.replace(",", ""))
        if suffix and suffix.lower() == "k":
            n *= 1000
        return int(n)

    low = to_num(m.group(1), m.group(2) or "")
    high = to_num(m.group(3), m.group(4) or "")
    interval = (
        "hour" if _HOURLY_HINT.search(text) else ("year" if _ANNUAL_HINT.search(text) else None)
    )

    # Annualize hourly ranges; leave others as-is.
    if interval == "hour":
        low = int(low * 2080) if low else None
        high = int(high * 2080) if high else None
        interval = "year"
    return low, high, "USD", interval


def annualize(value: float | None, interval: str | None) -> int | None:
    if value is None:
        return None
    if interval in ("hour", "hourly"):
        return int(value * 2080)
    if interval in ("month", "monthly"):
        return int(value * 12)
    return int(value)


def extract_tags(title: str, description: str) -> list[str]:
    """Lightweight keyword tags without a model (swap for the LLM pass)."""
    text = f"{title} {description}".lower()
    tags = []
    KNOWN = {
        "python",
        "typescript",
        "javascript",
        "go",
        "golang",
        "rust",
        "java",
        "kotlin",
        "swift",
        "c++",
        "c#",
        "react",
        "vue",
        "svelte",
        "node",
        "django",
        "flask",
        "fastapi",
        "postgres",
        "mysql",
        "sql",
        "redis",
        "kafka",
        "kubernetes",
        "docker",
        "terraform",
        "aws",
        "gcp",
        "azure",
        "ml",
        "machine learning",
        "llm",
        "ai",
        "data",
        "frontend",
        "backend",
        "full-stack",
        "fullstack",
        "infra",
        "security",
        "devops",
        "sre",
        "platform",
        "mobile",
        "ios",
        "android",
        "fintech",
        "payments",
    }
    for k in KNOWN:
        if k == "go" and " go " not in f" {text} " and not text.endswith(" go"):
            # avoid matching "go" inside arbitrary words like "google" — handled by
            # word-boundary check on the token list
            if re.search(rf"\b{k}\b", text):
                tags.append(k)
        elif re.search(rf"\b{re.escape(k)}\b", text):
            tags.append(k)
    # de-dup, preserve order
    seen, out = set(), []
    for t in tags:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out
