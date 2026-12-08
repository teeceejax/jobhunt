"""Score open roles against your profile and draft referral requests."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import psycopg

from .config import Config, get_config
from .contacts import contacts_at
from .notify import enqueue_alert

_TOKEN = re.compile(r"[a-z0-9+#.-]+")

# How a role is scored: what it asks for (skills) and who it wants (experience) are the
# score; text similarity is only a tiebreaker, because the built-in word-overlap
# embedding is weak (about 0.1 for strong matches, 0.23 at best). The job title is not
# scored on its own. A role that names 8 of your skills at your level scores about 0.91.
W_SKILLS, W_EXPERIENCE, W_SEMANTIC = 0.70, 0.25, 0.05
SEMANTIC_FULL = 0.25  # similarity at which the tiebreaker is maxed out
# Nobody's profile skills all appear in one posting, so cover this many for a full score.
SKILL_TARGET = 8

_JOB_COLUMNS = """
    j.job_uid, j.company_id, j.title, j.location, j.is_remote, j.salary_min, j.salary_max,
    j.currency, j.apply_url, j.first_seen_at, j.tags, j.seniority,
    LEFT(j.description_text, 8000) AS description_text,
    -- a freehire board is a search, so the employer is stored on the job itself
    CASE WHEN c.ats_provider = 'freehire' THEN COALESCE(j.department, c.name)
         ELSE c.name END AS company_name,
    c.slug AS company_slug,
    1 - (j.embedding <=> p.embedding) AS vec_score
"""
# Open roles at active boards.
_JOB_SOURCE = """
    FROM jobs j
    JOIN target_companies c ON c.id = j.company_id
    CROSS JOIN profile p
    WHERE j.status = 'open' AND j.embedding IS NOT NULL AND c.active
"""

# Seniority ladder shared by freehire's labels and common title words.
_LEVELS = {
    "intern": 0, "internship": 0,
    "junior": 1, "jr": 1, "entry": 1, "associate": 1,
    "middle": 2, "mid": 2, "intermediate": 2,
    "senior": 3, "sr": 3,
    "lead": 4, "staff": 4, "manager": 4,
    "principal": 5, "director": 5,
    "c_level": 6, "vp": 6, "head": 6,
}  # fmt: skip
_UNDER, _OVER = 0.30, 0.15  # fit lost per level a role is above / below you
# These titles are one leadership band; "Senior Director" must not read as just "Senior".
_LEADER_WORDS = {"director", "vp", "svp", "evp", "head"}
_LEADER_LEVEL = 5
# Feeds sometimes give a placeholder instead of a place. Don't hide those roles.
_UNKNOWN_LOCATION = re.compile(r"\s*(\d+ locations|unspecified)?\s*", re.I)


def _normal_words(text: str) -> str:
    """Lower-case words padded with spaces, so phrases only match whole words."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    words = ["senior" if w == "sr" else w for w in words]
    return f" {' '.join(words)} "


def _has_term(text: str, terms: str) -> bool:
    haystack = _normal_words(text)
    return any(_normal_words(t) in haystack for t in terms.split(",") if t.strip())


def wanted(job: dict, cfg: Config) -> bool:
    """Does the role pass your title and location filters?"""
    title = job["title"] or ""
    if cfg.title_include and not _has_term(title, cfg.title_include):
        return False
    if cfg.title_exclude and _has_term(title, cfg.title_exclude):
        return False
    if cfg.location_include and not job.get("is_remote"):
        location = job.get("location") or ""
        if not _UNKNOWN_LOCATION.fullmatch(location):
            return _has_term(location, cfg.location_include)
    return True


@lru_cache(maxsize=512)
def _skill_pattern(skill: str) -> re.Pattern[str]:
    return re.compile(r"(?<![a-z0-9+#])" + re.escape(skill.lower()) + r"(?![a-z0-9+#])")


def skill_match(job: dict, skills: list[str]) -> tuple[float, list[str]]:
    """Which of your skills the role mentions, and the 0-1 coverage that scores it."""
    text = " ".join(
        [job["title"] or "", *(job.get("tags") or []), job.get("description_text") or ""]
    )
    text = text.lower()
    found = [s for s in skills if s.strip() and _skill_pattern(s.strip()).search(text)]
    return min(1.0, len(found) / min(len(skills), SKILL_TARGET)) if skills else 0.0, found


def _years_to_level(years: int | None) -> int | None:
    if years is None:
        return None
    for limit, level in ((2, 1), (5, 2), (9, 3), (13, 4)):
        if years < limit:
            return level
    return 5


def _job_level(job: dict) -> int | None:
    title = _normal_words(job["title"])
    if _LEADER_WORDS & set(title.split()) or " vice president " in title:
        return _LEADER_LEVEL
    if " senior manager " in title:
        return _LEVELS["manager"]
    label = (job.get("seniority") or "").lower()
    if label in _LEVELS:
        return _LEVELS[label]
    words = _TOKEN.findall((job["title"] or "").lower())
    return next((_LEVELS[w] for w in words if w in _LEVELS), None)


def experience_fit(job: dict, years: int | None) -> float:
    """1.0 when the role is pitched at your level; neutral when either side is unknown."""
    mine, theirs = _years_to_level(years), _job_level(job)
    if mine is None or theirs is None:
        return 0.5
    gap = theirs - mine
    return max(0.0, 1.0 - (_UNDER * gap if gap > 0 else _OVER * -gap))


def assess(job: dict, profile: dict) -> dict[str, Any]:
    """Score one role against the profile, and say why."""
    vec = float(job["vec_score"])
    if vec != vec:  # NaN: pgvector returns it for an all-zero vector
        vec = 0.0
    coverage, found = skill_match(job, profile["skills"] or [])
    fit = experience_fit(job, profile.get("years_experience"))
    similarity = min(max(vec, 0.0) / SEMANTIC_FULL, 1.0)
    score = W_SKILLS * coverage + W_EXPERIENCE * fit + W_SEMANTIC * similarity
    return {"score": score, "matched_skills": found}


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
        if not wanted(job, cfg):
            continue
        result = assess(job, profile)
        if result["score"] < cfg.match_min_score:
            continue
        company_id = job.pop("company_id")
        for name in ("vec_score", "tags", "seniority", "description_text"):
            job.pop(name)
        out.append(
            {
                **job,
                "company": job["company_name"],
                "score": round(result["score"], 3),
                "matched_skills": result["matched_skills"],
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
        if not wanted(job, cfg):
            continue
        result = assess(job, profile)
        score = result["score"]
        if score < cfg.match_min_score:
            continue
        found += 1
        enqueue_alert(
            conn,
            kind="job_match",
            subject=f"New match: {job['title']} @ {job['company_name']} ({score * 100:.0f}%)",
            body=f"{_job_summary(job)}\nYour skills it mentions: "
            f"{', '.join(result['matched_skills']) or 'none named'}\n\nYour matches: {link}",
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
