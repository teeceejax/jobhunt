"""freehire adapter (job aggregator).

Unlike the per-company ATS adapters, a freehire "board" is a saved search. Its
``ats_config`` holds the query, and every matching open job is ingested under that
board. The API is public and needs no key:

    GET https://freehire.me/api/v1/jobs/search?q=...&sort=posted_at&limit=100&offset=N

Searches can match far more than we want to pull, so the result is capped at
``max_jobs``. A capped (or otherwise partial) feed is marked ``complete=False`` so the
reconciler never closes roles because they fell off the first page.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from ..config import get_config
from ..normalize import clean_text, infer_remote, normalize_title
from .base import FetchedJobs, NormalizedJob, fetch_with_retry

API = "https://freehire.me/api/v1/jobs/search"
PAGE = 100  # the API's maximum page size
MAX_QUERY_LEN = 200

# Config key -> freehire facet parameter. Several values of one facet match any of them.
FACETS = {
    "skills": "skills",
    "industries": "domains",
    "categories": "category",
    "seniority": "seniority",
    "work_mode": "work_mode",
}
_FACET_VALUE = re.compile(r"[a-z0-9][a-z0-9+#._-]{0,39}")


def validate_search(config: dict[str, Any]) -> dict[str, Any]:
    """Normalise a search config. It must filter by skill, industry or category."""
    out: dict[str, Any] = {}
    for key in FACETS:
        raw = config.get(key) or []
        values = raw.split(",") if isinstance(raw, str) else list(raw)
        values = sorted({str(v).strip().lower() for v in values if str(v).strip()})
        for v in values:
            if not _FACET_VALUE.fullmatch(v):
                raise ValueError(f"invalid {key} value '{v}'")
        if values:
            out[key] = values
    q = " ".join(str(config.get("q") or "").split())
    if len(q) > MAX_QUERY_LEN:
        raise ValueError(f"query is too long (max {MAX_QUERY_LEN} characters)")
    if q:
        out["q"] = q
    if not (set(out) & {"skills", "industries", "categories", "q"}):
        raise ValueError("a search needs at least one skill, industry or category")
    if config.get("max_jobs"):
        out["max_jobs"] = int(config["max_jobs"])
    return out


def _params(config: dict[str, Any]) -> dict[str, str]:
    params = {"sort": "posted_at"}
    if config.get("q"):
        # Look at what the role is, never at the employer's name.
        params.update(q=config["q"], q_fields="title,description")
    for key, param in FACETS.items():
        if config.get(key):
            params[param] = ",".join(config[key])
    return params


def _normalize(item: dict[str, Any], company: dict[str, Any]) -> NormalizedJob | None:
    ext_id = str(item.get("public_slug") or "").strip()
    title = normalize_title(item.get("title", ""))
    if not ext_id or not title:
        return None
    location = item.get("location") or "Unspecified"
    work_mode = str(item.get("work_mode") or "")
    employer = str(item.get("company") or "").strip() or None
    engagement = item.get("engagement") or []
    job = NormalizedJob(
        ats="freehire",
        slug=company["slug"],
        company_id=company["id"],
        external_id=ext_id,
        title=title,
        location=location,
        is_remote=work_mode == "remote"
        or bool(item.get("remote"))
        or infer_remote(title, location, work_mode),
        department=employer,  # the board is the search, so keep the real employer here
        employment_type=item.get("employment_type") or (engagement[0] if engagement else None),
        seniority=item.get("experience_level") or None,
        apply_url=item.get("url") or item.get("apply_url") or "",
        description_text=clean_text(item.get("description", "")),
        tags=[str(s) for s in (item.get("skills") or [])][:20],
    )
    return job.finalize()


async def fetch_freehire(client: httpx.AsyncClient, company: dict[str, Any]) -> FetchedJobs:
    config = company.get("ats_config") or {}
    search = validate_search(config)
    base = _params(search)
    cap = max(1, int(search.get("max_jobs") or get_config().freehire_max_jobs))

    jobs: list[NormalizedJob] = []
    seen: set[str] = set()
    total: int | None = None
    offset = 0
    while offset < cap and offset < 10_000:  # the API rejects offset + limit > 10000
        limit = min(PAGE, cap - offset, 10_000 - offset)
        resp = await fetch_with_retry(
            client,
            API,
            params={**base, "limit": limit, "offset": offset},
        )
        body = resp.json()
        meta = body.get("meta") or {}
        # A filter freehire doesn't understand silently widens (or empties) the search.
        if meta.get("ignored_params") or meta.get("ignored_values"):
            raise ValueError(
                "freehire ignored part of the search: "
                f"{meta.get('ignored_params') or meta.get('ignored_values')}"
            )
        rows = body.get("data") or []
        total = meta.get("total", total)
        for row in rows:
            job = _normalize(row, company)
            if job and job.job_uid not in seen:
                seen.add(job.job_uid)
                jobs.append(job)
        offset += limit
        if len(rows) < limit:
            break

    complete = total is not None and len(jobs) >= total
    return FetchedJobs(jobs, complete=complete, total=total)
