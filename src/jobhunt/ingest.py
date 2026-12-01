"""Ingestion orchestrator: fetch, normalize, reconcile, audit, match."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg

from .ats import FETCHERS, NormalizedJob
from .config import Config, get_config
from .db import connection
from .embedding import Embedder, embed_job_text
from .matching import enqueue_for_jobs
from .notify import dispatch_pending

log = logging.getLogger("jobhunt.ingest")
_SYNC_LOCK_ID = 0x6A6F6268  # arbitrary, unique to this app


def _now() -> datetime:
    return datetime.now(UTC)


def _embedding_literal(
    embedder: Embedder, job: NormalizedJob, description: str | None = None
) -> str:
    text = embed_job_text(
        {
            "title": job.title,
            "tags": job.tags,
            "department": job.department,
            "seniority": job.seniority,
            "description_text": job.description_text if description is None else description,
        }
    )
    return embedder.embed_db(text)


def _record_event(cur, job_uid: str, event_type: str, metadata: dict | None = None) -> None:
    cur.execute(
        "INSERT INTO job_events (job_uid, event_type, metadata) VALUES (%s, %s, %s)",
        (job_uid, event_type, json.dumps(metadata or {})),
    )


def reconcile(
    conn: psycopg.Connection,
    company: dict[str, Any],
    fetched_jobs: list[NormalizedJob],
    cfg: Config,
    embedder: Embedder,
) -> dict[str, Any]:
    """Upsert fetched jobs, detect new/closed/reposted roles, write audit events.

    Returns stats plus the list of newly-opened/reopened job_uids (matching hook input).
    """
    now = _now()
    fetched_uids = {j.job_uid for j in fetched_jobs}
    stats = {"new": 0, "updated": 0, "closed": 0, "reposted": 0, "reopened": 0}
    new_or_reopened: list[str] = []

    with conn.cursor() as cur:
        # Snapshot currently-open rows for this company.
        cur.execute(
            "SELECT * FROM jobs WHERE company_id = %s AND status = 'open'",
            (company["id"],),
        )
        existing_open = {row["job_uid"]: row for row in cur.fetchall()}
        prior_open_count = len(existing_open)

        for job in fetched_jobs:
            existing = existing_open.get(job.job_uid)

            # Never downgrade a known description to an empty one (provider feeds
            # like Workday may omit details on a given pass).
            if existing and not job.description_text and existing["description_text"]:
                description_text = existing["description_text"]
                description_hash = existing["description_hash"]
                # Fields that only the detail call provides must survive a list-only pass.
                for name in (
                    "location",
                    "salary_min",
                    "salary_max",
                    "salary_interval",
                    "currency",
                    "department",
                    "employment_type",
                    "tags",
                ):
                    if name == "location" or not getattr(job, name):
                        setattr(job, name, existing[name])
            else:
                description_text = job.description_text
                description_hash = job.description_hash
            emb = _embedding_literal(embedder, job, description=description_text)

            if existing:
                # Content change => record an 'updated' event.
                if job.description_text and existing["description_hash"] != job.description_hash:
                    _record_event(cur, job.job_uid, "updated", {"reason": "description_changed"})
                cur.execute(
                    """
                    UPDATE jobs SET
                        title = %s, location = %s, is_remote = %s,
                        salary_min = %s, salary_max = %s, salary_interval = %s, currency = %s,
                        department = %s, employment_type = %s, seniority = %s, tags = %s,
                        apply_url = %s, description_text = %s, description_hash = %s,
                        last_seen_at = %s, embedding = %s
                    WHERE job_uid = %s
                    """,
                    (
                        job.title,
                        job.location,
                        job.is_remote,
                        job.salary_min,
                        job.salary_max,
                        job.salary_interval,
                        job.currency,
                        job.department,
                        job.employment_type,
                        job.seniority,
                        job.tags,
                        job.apply_url,
                        description_text,
                        description_hash,
                        now,
                        emb,
                        job.job_uid,
                    ),
                )
                stats["updated"] += 1
                continue

            # New or revived posting. Determine repost/ghost status by title history.
            cur.execute(
                """
                SELECT job_uid, status, repost_count, closed_at FROM jobs
                WHERE job_uid = %s
                """,
                (job.job_uid,),
            )
            prev = cur.fetchone()

            cur.execute(
                """
                SELECT COUNT(*) AS n, COALESCE(MAX(closed_at), NULL) AS last_closed
                FROM jobs
                WHERE company_id = %s AND title_hash = %s AND status = 'closed'
                  AND closed_at >= %s
                """,
                (company["id"], job.title_hash, _window_start(cfg)),
            )
            ghost_row = cur.fetchone()
            prior_closes = ghost_row["n"] or 0

            is_reopen = prev is not None and prev["status"] == "closed"
            is_ghost = prior_closes > 0 or is_reopen
            repost_count = max(prev["repost_count"] if prev else 0, prior_closes)
            if is_reopen:
                repost_count = max(repost_count, (prev["repost_count"] or 0) + 1)

            cur.execute(
                """
                INSERT INTO jobs (
                    job_uid, company_id, external_id, title, title_hash,
                    location, is_remote, salary_min, salary_max, salary_interval, currency,
                    department, employment_type, seniority, tags, apply_url,
                    description_text, description_hash, status, repost_count,
                    first_seen_at, last_seen_at, closed_at, embedding
                )
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        'open',%s,%s,%s,NULL,%s)
                ON CONFLICT (job_uid) DO UPDATE SET
                    status = 'open', closed_at = NULL,
                    repost_count = GREATEST(jobs.repost_count, EXCLUDED.repost_count),
                    last_seen_at = EXCLUDED.last_seen_at,
                    embedding = EXCLUDED.embedding,
                    title = EXCLUDED.title,
                    location = EXCLUDED.location,
                    is_remote = EXCLUDED.is_remote,
                    salary_min = EXCLUDED.salary_min,
                    salary_max = EXCLUDED.salary_max,
                    salary_interval = EXCLUDED.salary_interval,
                    currency = EXCLUDED.currency,
                    department = EXCLUDED.department,
                    employment_type = EXCLUDED.employment_type,
                    seniority = EXCLUDED.seniority,
                    tags = EXCLUDED.tags,
                    apply_url = EXCLUDED.apply_url,
                    description_text = COALESCE(
                        NULLIF(EXCLUDED.description_text, ''), jobs.description_text),
                    description_hash = CASE WHEN EXCLUDED.description_text = ''
                        THEN jobs.description_hash ELSE EXCLUDED.description_hash END
                """,
                (
                    job.job_uid,
                    job.company_id,
                    job.external_id,
                    job.title,
                    job.title_hash,
                    job.location,
                    job.is_remote,
                    job.salary_min,
                    job.salary_max,
                    job.salary_interval,
                    job.currency,
                    job.department,
                    job.employment_type,
                    job.seniority,
                    job.tags,
                    job.apply_url,
                    job.description_text,
                    job.description_hash,
                    repost_count,
                    now,
                    now,
                    emb,
                ),
            )

            event_type = "reopened" if is_reopen else "opened"
            _record_event(cur, job.job_uid, event_type, {"ghost": is_ghost})
            new_or_reopened.append(job.job_uid)
            if is_reopen:
                stats["reopened"] += 1
            else:
                stats["new"] += 1
            if is_ghost:
                stats["reposted"] += 1

        # --- Close roles missing from a non-truncated fetch (anti-ghost guard) ---
        missing_uids = set(existing_open.keys()) - fetched_uids
        if missing_uids:
            complete = getattr(fetched_jobs, "complete", True)
            guarded = (not complete) or _is_truncated(fetched_jobs, prior_open_count, cfg)
            if guarded:
                log.warning(
                    "[%s] refusing to close %d roles: %s (%d fetched vs %d previously open)",
                    company["name"],
                    len(missing_uids),
                    "feed was capped/incomplete" if not complete else "fetch looks truncated",
                    len(fetched_jobs),
                    prior_open_count,
                )
                stats["guard_triggered"] = True
            else:
                for uid in missing_uids:
                    _record_event(cur, uid, "closed", {"reason": "missing_from_feed"})
                cur.execute(
                    "UPDATE jobs SET status = 'closed', closed_at = %s WHERE job_uid = ANY(%s)",
                    (now, list(missing_uids)),
                )
                stats["closed"] = len(missing_uids)

    conn.commit()
    return {"stats": stats, "new_or_reopened": new_or_reopened}


def _window_start(cfg: Config) -> datetime:
    return _now() - timedelta(days=cfg.repost_window_days)


def _is_truncated(fetched_jobs: list[NormalizedJob], prior_open: int, cfg: Config) -> bool:
    """Guard against mass false-closes on a partial/glitchy API response."""
    if prior_open <= cfg.close_guard_min_floor:
        return len(fetched_jobs) == 0
    if len(fetched_jobs) == 0:
        return True
    return len(fetched_jobs) < cfg.close_guard_ratio * prior_open


def _reconcile_and_match(
    company: dict[str, Any], jobs: list[NormalizedJob], cfg: Config, embedder: Embedder
) -> dict[str, Any]:
    """Blocking DB and matching work for one board, run off the event loop."""
    with connection(cfg) as conn:
        result = reconcile(conn, company, jobs, cfg, embedder)
        stats = result["stats"]
        stats["fetched"] = len(jobs)
        # The first successful sync of a board is the baseline: those roles show up in
        # your shortlist, but only roles that appear afterwards raise alerts.
        if company.get("last_success_at"):
            stats["matched"] = enqueue_for_jobs(conn, result["new_or_reopened"], cfg)
    return stats


async def sync_company(
    client: httpx.AsyncClient,
    company: dict[str, Any],
    cfg: Config,
    embedder: Embedder,
) -> dict[str, Any]:
    """Fetch and reconcile one board. Never raises; failures are recorded."""
    fetcher = FETCHERS[company["ats_provider"]]
    run_id = _start_run(cfg, company["id"])
    try:
        jobs = await fetcher(client, company)
        # Reconcile, embedding and matching block, so keep them off the event loop.
        stats = await asyncio.to_thread(_reconcile_and_match, company, jobs, cfg, embedder)
        status = "partial" if stats.get("guard_triggered") else "ok"
        _finish_run(cfg, run_id, status, stats)
        _mark_company_ok(cfg, company["id"], len(jobs))
        log.info(
            "Synced %-20s | total=%3d new=%2d reopened=%2d closed=%2d repost=%2d",
            company["name"],
            len(jobs),
            stats["new"],
            stats["reopened"],
            stats["closed"],
            stats["reposted"],
        )
        return {"company": company["name"], "stats": stats, "fetched": len(jobs)}
    except Exception as exc:  # noqa: BLE001 - one bad board must not stop the run
        if isinstance(exc, httpx.HTTPStatusError):
            message = f"http {exc.response.status_code}"
            log.error("Failed syncing %s: %s", company["name"], message)
        elif isinstance(exc, httpx.TransportError):
            message = str(exc) or type(exc).__name__
            log.error("Failed syncing %s: %s", company["name"], message)
        else:
            message = str(exc) or type(exc).__name__
            log.exception("Failed syncing %s", company["name"])
        _finish_run(cfg, run_id, "failed", error=message)
        _mark_company_failure(cfg, company["id"], message)
        return {"company": company["name"], "error": message}


# ---------------------------------------------------------------------------
# Run bookkeeping (each helper uses its own short-lived connection).
# ---------------------------------------------------------------------------
def _execute(cfg: Config, sql: str, params: tuple = ()) -> list[dict]:
    with connection(cfg) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []


def _start_run(cfg: Config, company_id: int) -> int:
    rows = _execute(
        cfg, "INSERT INTO sync_runs (company_id) VALUES (%s) RETURNING id", (company_id,)
    )
    return rows[0]["id"]


def _finish_run(
    cfg: Config, run_id: int, status: str, stats: dict | None = None, error: str | None = None
) -> None:
    stats = stats or {}
    _execute(
        cfg,
        """
        UPDATE sync_runs SET finished_at = NOW(), status = %s, error = %s,
            fetched_count = %s, new_count = %s, updated_count = %s,
            closed_count = %s, repost_count = %s
        WHERE id = %s
        """,
        (
            status,
            error,
            stats.get("fetched", 0),
            stats.get("new", 0),
            stats.get("updated", 0),
            stats.get("closed", 0),
            stats.get("reposted", 0),
            run_id,
        ),
    )


def _mark_company_ok(cfg: Config, company_id: int, job_count: int) -> None:
    _execute(
        cfg,
        "UPDATE target_companies SET last_synced_at = NOW(), last_success_at = NOW(), "
        "last_error = NULL, last_job_count = %s, consecutive_failures = 0 WHERE id = %s",
        (job_count, company_id),
    )


def _mark_company_failure(cfg: Config, company_id: int, error: str) -> None:
    _execute(
        cfg,
        "UPDATE target_companies SET last_synced_at = NOW(), last_error = %s, "
        "consecutive_failures = consecutive_failures + 1 WHERE id = %s",
        (error, company_id),
    )


class SyncInProgress(RuntimeError):
    """Another process or task is already syncing this database."""


async def run_all(cfg: Config | None = None, only: str | None = None) -> list[dict[str, Any]]:
    """Sync every active board (or one slug), then deliver any new alerts."""
    cfg = cfg or get_config()
    # A database advisory lock stops the server and the CLI from syncing at once.
    lock = psycopg.connect(cfg.database_url, autocommit=True)
    try:
        if not lock.execute("SELECT pg_try_advisory_lock(%s)", (_SYNC_LOCK_ID,)).fetchone()[0]:
            raise SyncInProgress("a sync is already running")
        return await _run_locked(cfg, only)
    finally:
        lock.close()  # releases the lock


async def _run_locked(cfg: Config, only: str | None) -> list[dict[str, Any]]:
    # We hold the lock, so any run still marked 'running' was interrupted.
    _execute(
        cfg,
        "UPDATE sync_runs SET status = 'failed', error = 'interrupted', finished_at = NOW() "
        "WHERE status = 'running'",
    )
    query = "SELECT * FROM target_companies WHERE active"
    companies = _execute(cfg, query + " AND slug = %s", (only,)) if only else _execute(cfg, query)
    if not companies:
        log.warning("No matching active boards.")
        return []

    embedder = Embedder()
    sem = asyncio.Semaphore(max(1, cfg.poll_concurrency))
    headers = {"User-Agent": cfg.user_agent, "Accept": "application/json"}

    async with httpx.AsyncClient(
        timeout=cfg.http_timeout, follow_redirects=True, headers=headers
    ) as client:

        async def _one(company: dict) -> dict[str, Any]:
            async with sem:
                return await sync_company(client, company, cfg, embedder)

        results = await asyncio.gather(*[_one(c) for c in companies])

    if cfg.auto_dispatch:
        try:
            await asyncio.to_thread(dispatch_pending, cfg)
        except Exception:  # noqa: BLE001
            log.exception("Alert delivery failed")
    return results
