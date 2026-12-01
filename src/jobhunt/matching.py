"""Score open roles against your profile and draft referral requests."""

from __future__ import annotations

import re
from typing import Any

import psycopg

from .config import Config, get_config
from .contacts import contacts_at
from .notify import enqueue_alert

_TOKEN = re.compile(r"[a-z0-9+#.-]+")

_JOB_COLUMNS = """
    j.job_uid, j.company_id, j.title, j.location, j.is_remote, j.salary_min, j.salary_max,
    j.currency, j.apply_url, j.first_seen_at,
    c.name AS company_name, c.slug AS company_slug,
    1 - (j.embedding <=> p.embedding) AS vec_score
"""
# Open roles at active boards; if any board is marked "focus", only those.
_JOB_SOURCE = """
    FROM jobs j
    JOIN target_companies c ON c.id = j.company_id
    CROSS JOIN profile p
    WHERE j.status = 'open' AND j.embedding IS NOT NULL AND c.active
      AND (c.focus OR NOT EXISTS (SELECT 1 FROM target_companies WHERE focus AND active))
"""


def _title_overlap(job_title: str, target_titles: list[str]) -> float:
    """Best fraction of any target title's words that appear in the job title."""
    job_tokens = set(_TOKEN.findall((job_title or "").lower()))
    best = 0.0
    for target in target_titles or []:
        words = set(_TOKEN.findall(target.lower()))
        if words:
            best = max(best, len(words & job_tokens) / len(words))
    return best


def _score(job: dict, target_titles: list[str]) -> float:
    vec = float(job["vec_score"])
    if vec != vec:  # NaN: pgvector returns it for an all-zero vector
        vec = 0.0
    return 0.65 * vec + 0.35 * _title_overlap(job["title"], target_titles)


def _load_profile(conn: psycopg.Connection) -> dict | None:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile")
        return cur.fetchone()


def matches(
    conn: psycopg.Connection, cfg: Config | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    """Your shortlist: open roles ranked by fit, with contacts and tracker state."""
    cfg = cfg or get_config()
    profile = _load_profile(conn)
    if not profile:
        return []
    with conn.cursor() as cur:
        cur.execute(f"SELECT {_JOB_COLUMNS} {_JOB_SOURCE}")
        jobs = cur.fetchall()
        cur.execute("SELECT DISTINCT company_id FROM contacts WHERE company_id IS NOT NULL")
        connected = {r["company_id"] for r in cur.fetchall()}
        cur.execute("SELECT id, job_uid, stage, notes FROM applications")
        tracked = {r["job_uid"]: r for r in cur.fetchall()}

    out: list[dict[str, Any]] = []
    for job in jobs:
        score = _score(job, profile["target_titles"])
        if score < cfg.match_min_score:
            continue
        company_id = job.pop("company_id")
        job.pop("vec_score")
        out.append(
            {
                **job,
                "company": job["company_name"],
                "score": round(score, 3),
                "has_connector": company_id in connected,
                "application": tracked.get(job["job_uid"]),
            }
        )
    out.sort(key=lambda m: (m["score"], m["first_seen_at"]), reverse=True)
    return out[:limit]


def enqueue_for_jobs(conn: psycopg.Connection, job_uids: list[str], cfg: Config) -> int:
    """Queue alerts for newly opened roles that fit. Idempotent. Returns matches found."""
    profile = _load_profile(conn)
    if not profile or not job_uids:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {_JOB_COLUMNS} {_JOB_SOURCE} AND j.job_uid = ANY(%s)", (list(job_uids),)
        )
        jobs = cur.fetchall()

    found = 0
    link = f"{cfg.public_base_url.rstrip('/')}/me"
    for job in jobs:
        score = _score(job, profile["target_titles"])
        if score < cfg.match_min_score:
            continue
        found += 1
        enqueue_alert(
            conn,
            kind="job_match",
            subject=f"New match: {job['title']} @ {job['company_name']} ({score * 100:.0f}%)",
            body=f"{_job_summary(job)}\n\nYour matches: {link}",
            channel=cfg.notify_channel,
            job_uid=job["job_uid"],
        )
        if score < cfg.warm_intro_min_score:
            continue
        for contact in contacts_at(conn, job["company_id"]):
            enqueue_alert(
                conn,
                kind="warm_intro",
                subject=f"You know someone at {job['company_name']}: {job['title']}",
                body=(
                    f"Draft to {contact['name']}:\n\n{_intro_text(job, profile, contact)}"
                    f"\n\nYour matches: {link}"
                ),
                channel=cfg.notify_channel,
                job_uid=job["job_uid"],
                contact_id=contact["id"],
            )
    conn.commit()
    return found


def _salary_text(job: dict) -> str:
    currency = job["currency"] or "USD"
    if job["salary_min"] and job["salary_max"]:
        return f"{currency} {job['salary_min']:,}–{job['salary_max']:,}"
    if job["salary_min"]:
        return f"{currency} {job['salary_min']:,}+"
    return "not disclosed"


def _job_summary(job: dict) -> str:
    return "\n".join(
        [
            f"{job['title']} @ {job['company_name']}",
            f"Location: {job['location'] or 'not listed'}",
            f"Pay: {_salary_text(job)}",
            f"Apply: {job['apply_url']}",
        ]
    )


def _intro_text(job: dict, profile: dict, contact: dict) -> str:
    background = (profile["proof_summary"] or "").strip().rstrip(".")
    link = profile["proof_url"]
    parts = [
        f"Hi {contact['name']}, I saw that {job['company_name']} has an opening for "
        f"“{job['title']}” and I'm interested.",
    ]
    if background:
        parts.append(f"Relevant background: {background}.")
    if link:
        parts.append(f"My work: {link}")
    parts.append(
        "Would you be open to referring me, or pointing me to the right person? "
        f"The role: {job['apply_url']}"
    )
    return " ".join(parts) + f"\n\nThanks,\n{profile['name']}"


def intro_draft(conn: psycopg.Connection, job_uid: str) -> dict[str, Any]:
    """A copy-ready referral request, if you know someone at the job's company."""
    profile = _load_profile(conn)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT j.*, c.name AS company_name FROM jobs j "
            "JOIN target_companies c ON c.id = j.company_id WHERE j.job_uid = %s",
            (job_uid,),
        )
        job = cur.fetchone()
    if not profile:
        return {"available": False, "reason": "set up your profile first", "draft": None}
    if not job:
        return {"available": False, "reason": "job not found", "draft": None}
    people = contacts_at(conn, job["company_id"])
    if not people:
        return {
            "available": False,
            "draft": None,
            "reason": f"no contact at {job['company_name']} yet",
        }
    contact = people[0]
    return {
        "available": True,
        "contact": {k: contact[k] for k in ("id", "name", "relationship")},
        "draft": _intro_text(job, profile, contact),
    }
