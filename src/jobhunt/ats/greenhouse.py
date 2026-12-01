"""Greenhouse boards-api adapter."""

from __future__ import annotations

from typing import Any

import httpx

from ..normalize import clean_text, infer_remote, normalize_title, parse_salary
from .base import NormalizedJob, fetch_with_retry


async def fetch_greenhouse(
    client: httpx.AsyncClient, company: dict[str, Any]
) -> list[NormalizedJob]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{company['slug']}/jobs?content=true"
    resp = await fetch_with_retry(client, url)
    data = resp.json()

    jobs: list[NormalizedJob] = []
    for item in data.get("jobs", []):
        ext_id = str(item["id"])
        title = normalize_title(item.get("title", ""))
        location = (item.get("location") or {}).get("name", "Unspecified")
        content = clean_text(item.get("content", ""))
        dept = clean_text((item.get("departments") or [{}])[0].get("name", "")) or None

        # Greenhouse sometimes exposes pay input ranges; parse them if present.
        salary_min = salary_max = salary_interval = currency = None
        pay = item.get("pay_input_ranges") or []
        if pay:
            rng = pay[0] or {}
            salary_min = rng.get("min_value")
            salary_max = rng.get("max_value")
            currency = rng.get("currency")
            salary_interval = rng.get("interval") or "year"

        # Fall back to prose extraction when structured pay is absent.
        if salary_min is None:
            salary_min, salary_max, currency, salary_interval = parse_salary(
                content, (None, None, None, None)
            )

        job = NormalizedJob(
            ats="greenhouse",
            slug=company["slug"],
            company_id=company["id"],
            external_id=ext_id,
            title=title,
            location=location,
            is_remote=infer_remote(title, location, (item.get("workplace_type") or "")),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_interval=salary_interval,
            currency=currency,
            department=dept,
            apply_url=item.get("absolute_url", ""),
            description_text=content,
        )
        jobs.append(job.finalize())
    return jobs
