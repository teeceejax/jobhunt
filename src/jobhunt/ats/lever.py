"""Lever postings adapter."""

from __future__ import annotations

from typing import Any

import httpx

from ..normalize import annualize, clean_text, infer_remote, normalize_title
from .base import NormalizedJob, fetch_with_retry


async def fetch_lever(client: httpx.AsyncClient, company: dict[str, Any]) -> list[NormalizedJob]:
    url = f"https://api.lever.co/v0/postings/{company['slug']}?mode=json"
    resp = await fetch_with_retry(client, url)
    data = resp.json()

    jobs: list[NormalizedJob] = []
    for item in data:
        ext_id = str(item["id"])
        title = normalize_title(item.get("text", ""))
        categories = item.get("categories") or {}
        location = categories.get("location") or "Unspecified"
        workplace = categories.get("commitment") or ""
        department = categories.get("team") or None

        salary = item.get("salaryRange") or {}
        interval = (salary.get("interval") or "").lower() or None
        salary_min = annualize(salary.get("min"), interval)
        salary_max = annualize(salary.get("max"), interval)

        job = NormalizedJob(
            ats="lever",
            slug=company["slug"],
            company_id=company["id"],
            external_id=ext_id,
            title=title,
            location=location,
            is_remote=infer_remote(title, location, workplace),
            salary_min=salary_min,
            salary_max=salary_max,
            salary_interval="year" if interval else None,
            currency=salary.get("currency"),
            department=department,
            employment_type=workplace or None,
            apply_url=item.get("hostedUrl", ""),
            description_text=clean_text(item.get("description", "")),
        )
        jobs.append(job.finalize())
    return jobs
