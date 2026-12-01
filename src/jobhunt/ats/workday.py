"""Workday adapter (enterprise / university / civic boards).

Workday exposes an unauthenticated JSON API per career site:

    POST https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{board}/jobs
    GET  https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{board}{externalPath}

The list endpoint pages 20 rows at a time and returns only title / location /
requisition id; the description lives in the per-job detail call. Because a board
can have thousands of roles, we cap how much we pull per board and mark the result
``complete=False`` — the reconciler then refuses to close anything from that feed.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

from ..config import get_config
from ..normalize import clean_text, infer_remote, normalize_title, parse_salary
from .base import FetchedJobs, NormalizedJob, request_with_retry

log = logging.getLogger("jobhunt.ats.workday")

_PAGE = 20

# https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite
# https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site
_WD_URL_RE = re.compile(
    r"^https?://(?P<tenant>[a-z0-9-]+)\.(?P<host>wd\d+)\.(?:myworkdayjobs|myworkdaysite)\.com/"
    r"(?:[a-z]{2}-[A-Z]{2}/)?(?P<board>[^/?#]+)",
    re.I,
)


def parse_workday_url(url: str) -> dict[str, str]:
    """Extract {tenant, host, board} from a Workday career-site URL."""
    m = _WD_URL_RE.match((url or "").strip())
    if not m:
        raise ValueError(
            "expected a Workday URL like https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
        )
    return {
        "tenant": m.group("tenant").lower(),
        "host": m.group("host").lower(),
        "board": m.group("board"),
    }


def _req_id(posting: dict[str, Any]) -> str:
    bullet = posting.get("bulletFields") or []
    if bullet and bullet[0]:
        return str(bullet[0])
    path = posting.get("externalPath") or ""
    return path.rstrip("/").rsplit("/", 1)[-1] or str(posting.get("id") or "")


def build_job(
    company: dict[str, Any],
    posting: dict[str, Any],
    detail: dict[str, Any],
    tenant: str,
    host: str,
    board: str,
) -> NormalizedJob:
    title = normalize_title(posting.get("title") or detail.get("title") or "")
    location = detail.get("location") or posting.get("locationsText") or "Unspecified"
    description = clean_text(detail.get("jobDescription") or "")
    apply_url = detail.get("externalUrl") or (
        f"https://{tenant}.{host}.myworkdayjobs.com/en-US/{board}{posting.get('externalPath', '')}"
    )

    salary_min, salary_max, currency, interval = parse_salary(description, (None, None, None, None))

    job = NormalizedJob(
        ats="workday",
        slug=company["slug"],
        company_id=company["id"],
        external_id=_req_id(posting),
        title=title,
        location=location,
        is_remote=infer_remote(title, location),
        salary_min=salary_min,
        salary_max=salary_max,
        salary_interval=interval,
        currency=currency,
        department=detail.get("jobFamilyGroup") or detail.get("jobFamily") or None,
        employment_type=detail.get("timeType") or None,
        apply_url=apply_url,
        description_text=description,
    )
    return job.finalize()


async def _fetch_detail(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    url: str,
    retries: int = 4,
    delay: float = 0.4,
) -> dict[str, Any]:
    """Fetch one job's detail, respecting Workday's aggressive 429 rate limiting."""
    async with sem:
        for attempt in range(retries + 1):
            try:
                resp = await client.get(url)
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after else 2.0 * (attempt + 1)
                    await asyncio.sleep(min(max(wait, 2.0), 20.0))
                    continue
                resp.raise_for_status()
                if delay:
                    await asyncio.sleep(delay)
                return resp.json().get("jobPostingInfo") or {}
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                if attempt >= retries:
                    log.debug("workday detail failed for %s: %s", url, exc)
                    return {}
                await asyncio.sleep(1.0 * (attempt + 1))
            except Exception as exc:  # noqa: BLE001
                log.debug("workday detail parse error for %s: %s", url, exc)
                return {}
        return {}


def _existing_with_descriptions(company: dict[str, Any]) -> set[str]:
    """External ids we already have a real description for (skip re-fetching)."""
    from ..db import connection

    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT external_id FROM jobs WHERE company_id = %s "
                    "AND description_text IS NOT NULL AND length(description_text) > 60",
                    (company["id"],),
                )
                return {r["external_id"] for r in cur.fetchall()}
    except Exception:  # noqa: BLE001 - enrichment is best-effort
        return set()


async def fetch_workday(client: httpx.AsyncClient, company: dict[str, Any]) -> FetchedJobs:
    cfg = get_config()
    wd = company.get("ats_config") or {}
    tenant, host, board = wd.get("tenant"), wd.get("host"), wd.get("board")
    if not all([tenant, host, board]):
        raise ValueError("workday company is missing ats_config {tenant, host, board}")

    base = f"https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{board}"
    list_url = f"{base}/jobs"

    postings: list[dict[str, Any]] = []
    offset = 0
    total: int | None = None
    while offset < cfg.workday_max_jobs:
        resp = await request_with_retry(
            client,
            "POST",
            list_url,
            json={"appliedFacets": {}, "limit": _PAGE, "offset": offset, "searchText": ""},
        )
        data = resp.json()
        if total is None:
            total = data.get("total")
        batch = data.get("jobPostings") or []
        if not batch:
            break
        postings.extend(batch)
        offset += len(batch)
        if total is not None and offset >= total:
            break

    complete = total is not None and len(postings) >= total
    postings = postings[: cfg.workday_max_jobs]
    if not complete:
        log.warning(
            "[%s] workday feed capped at %d of %s roles — closes will be skipped",
            company["name"],
            len(postings),
            total if total is not None else "?",
        )

    # Details are one request each and Workday rate-limits hard, so only fetch
    # them for roles we don't already have a description for. Steady-state syncs
    # therefore cost ~0 detail calls (only genuinely new roles).
    details_by_path: dict[str, dict[str, Any]] = {}
    if cfg.workday_fetch_details and postings:
        done = _existing_with_descriptions(company)
        need = [p for p in postings if _req_id(p) not in done]
        if need:
            sem = asyncio.Semaphore(max(1, cfg.workday_concurrency))
            results = await asyncio.gather(
                *[_fetch_detail(client, sem, f"{base}{p.get('externalPath', '')}") for p in need]
            )
            details_by_path = {
                p.get("externalPath", ""): r for p, r in zip(need, results, strict=True)
            }
            log.info(
                "[%s] fetched %d workday detail(s) (%d already enriched)",
                company["name"],
                len(need),
                len(postings) - len(need),
            )

    jobs = [
        build_job(
            company, p, details_by_path.get(p.get("externalPath", ""), {}), tenant, host, board
        )
        for p in postings
    ]
    return FetchedJobs(jobs, complete=complete, total=total)
