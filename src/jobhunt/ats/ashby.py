"""Ashby posting-api adapter."""

from __future__ import annotations

from typing import Any

import httpx

from ..normalize import clean_text, infer_remote, normalize_title
from .base import NormalizedJob, fetch_with_retry

# Ashby intervals look like "1 YEAR" or "1 HOUR".
_PER_YEAR = {"YEAR": 1, "MONTH": 12, "WEEK": 52, "DAY": 260, "HOUR": 2080}


def _salary(compensation: dict[str, Any]) -> tuple[int | None, int | None, str | None]:
    """The first salary component, converted to a yearly range."""
    for tier in compensation.get("compensationTiers") or []:
        for part in tier.get("components") or []:
            if part.get("compensationType") != "Salary":
                continue
            words = str(part.get("interval") or "1 YEAR").upper().split()
            factor = _PER_YEAR.get(words[-1] if words else "YEAR")
            if factor is None:
                continue
            low = _yearly(part.get("minValue"), factor)
            high = _yearly(part.get("maxValue"), factor)
            if low or high:
                return low, high, part.get("currencyCode")
    return None, None, None


def _yearly(value: Any, factor: int) -> int | None:
    """Ashby values may be strings; zero means "not given"."""
    try:
        return int(float(value) * factor) or None
    except (TypeError, ValueError):
        return None


async def fetch_ashby(client: httpx.AsyncClient, company: dict[str, Any]) -> list[NormalizedJob]:
    url = (
        f"https://api.ashbyhq.com/posting-api/job-board/{company['slug']}?includeCompensation=true"
    )
    resp = await fetch_with_retry(client, url)
    data = resp.json()

    jobs: list[NormalizedJob] = []
    for item in data.get("jobs", []):
        ext_id = str(item["id"])
        title = normalize_title(item.get("title", ""))
        location = item.get("location") or "Unspecified"
        is_remote = bool(item.get("isRemote")) or infer_remote(title, location)

        salary_min, salary_max, currency = _salary(item.get("compensation") or {})

        job = NormalizedJob(
            ats="ashby",
            slug=company["slug"],
            company_id=company["id"],
            external_id=ext_id,
            title=title,
            location=location,
            is_remote=is_remote,
            salary_min=salary_min,
            salary_max=salary_max,
            salary_interval="year" if salary_min or salary_max else None,
            currency=currency,
            department=(item.get("department") or None),
            employment_type=(item.get("employmentType") or None),
            apply_url=item.get("jobUrl", ""),
            description_text=clean_text(item.get("descriptionHtml", "")),
        )
        jobs.append(job.finalize())
    return jobs
