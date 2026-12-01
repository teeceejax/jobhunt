"""ATS adapter base + shared fetch machinery."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..normalize import description_hash, extract_tags, safe_url, title_hash

log = logging.getLogger("jobhunt.ats")


@dataclass
class NormalizedJob:
    company_id: int
    external_id: str
    title: str
    location: str = "Unspecified"
    is_remote: bool = False
    salary_min: int | None = None
    salary_max: int | None = None
    salary_interval: str | None = None
    currency: str | None = None
    department: str | None = None
    employment_type: str | None = None
    seniority: str | None = None
    apply_url: str = ""
    description_text: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def job_uid(self) -> str:
        return f"{self.ats}:{self.slug}:{self.external_id}"

    # set by adapter before returning
    ats: str = ""
    slug: str = ""

    def finalize(self) -> NormalizedJob:
        self.apply_url = safe_url(self.apply_url)
        self.title_hash = title_hash(self.company_id, self.title)
        self.description_hash = description_hash(self.description_text)
        if not self.tags:
            self.tags = extract_tags(self.title, self.description_text)
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_uid": self.job_uid,
            "company_id": self.company_id,
            "external_id": self.external_id,
            "title": self.title,
            "title_hash": self.title_hash,
            "location": self.location,
            "is_remote": self.is_remote,
            "salary_min": self.salary_min,
            "salary_max": self.salary_max,
            "salary_interval": self.salary_interval,
            "currency": self.currency,
            "department": self.department,
            "employment_type": self.employment_type,
            "seniority": self.seniority,
            "tags": self.tags,
            "apply_url": self.apply_url,
            "description_text": self.description_text,
            "description_hash": self.description_hash,
        }


Fetcher = Callable[[httpx.AsyncClient, dict[str, Any]], Awaitable[list["NormalizedJob"]]]


class FetchedJobs(list):
    """A list of jobs that knows whether the fetch saw the *whole* board.

    Workday boards are paged 20 at a time and can exceed any sane cap, so we may
    return a capped slice. ``complete=False`` tells the reconciler to skip closes
    entirely (a capped feed can't prove a role is gone).
    """

    def __init__(self, iterable=(), *, complete: bool = True, total: int | None = None):
        super().__init__(iterable)
        self.complete = complete
        self.total = total


async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    retries: int = 2,
    backoff: float = 0.8,
    **kwargs,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code == 429:
                # Respect Retry-After; Workday rate-limits per IP and can be strict.
                retry_after = resp.headers.get("Retry-After")
                wait = float(retry_after) if retry_after else backoff * (2**attempt) * 2
                if attempt < retries:
                    await asyncio.sleep(min(max(wait, 1.0), 20.0))
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            return resp
        except (httpx.HTTPStatusError, httpx.TransportError) as exc:
            last_exc = exc
            if attempt < retries:
                await asyncio.sleep(backoff * (2**attempt))
    if last_exc is None:
        raise ValueError("retries must be zero or more")
    raise last_exc


async def fetch_with_retry(
    client: httpx.AsyncClient,
    url: str,
    retries: int = 2,
    backoff: float = 0.8,
    **kwargs,
) -> httpx.Response:
    return await request_with_retry(client, "GET", url, retries, backoff, **kwargs)
