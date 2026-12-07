"""Your profile: the skills and experience that roles are matched against."""

from __future__ import annotations

import re
from typing import Any

import psycopg

from .embedding import Embedder, embed_profile_text

_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_URL_RE = re.compile(r"https?://\S+", re.I)


class ProfileError(ValueError):
    """The profile failed validation."""


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(s for s in (str(item).strip() for item in value) if s))


def get_profile(conn: psycopg.Connection) -> dict[str, Any] | None:
    """Return the profile (without its embedding), or None if not set up yet."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT name, email, headline, target_titles, skills, years_experience, "
            "proof_url, proof_summary, updated_at FROM profile"
        )
        return cur.fetchone()


def save_profile(conn: psycopg.Connection, data: dict[str, Any]) -> dict[str, Any]:
    """Create or replace the profile."""
    text = {
        k: (data.get(k) or "").strip()
        for k in ("name", "email", "headline", "proof_url", "proof_summary")
    }
    titles = _str_list(data.get("target_titles"))
    skills = _str_list(data.get("skills"))
    if not text["name"]:
        raise ProfileError("name is required")
    if text["email"] and not _EMAIL_RE.fullmatch(text["email"]):
        raise ProfileError("that email address doesn't look valid")
    if not skills:
        raise ProfileError("at least one skill is required")
    years = data.get("years_experience")
    if years in ("", None):
        years = None
    else:
        try:
            years = int(years)
        except (TypeError, ValueError):
            raise ProfileError("years of experience must be a whole number") from None
        if not 0 <= years <= 60:
            raise ProfileError("years of experience must be between 0 and 60")
    if text["proof_url"] and not _URL_RE.fullmatch(text["proof_url"]):
        raise ProfileError("the portfolio link must start with http:// or https://")

    embedding = Embedder().embed_db(
        embed_profile_text(
            {"headline": text["headline"], "target_titles": titles, "skills": skills}
        )
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO profile (name, email, headline, target_titles, skills, years_experience,
                                 proof_url, proof_summary, embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                name = EXCLUDED.name, email = EXCLUDED.email, headline = EXCLUDED.headline,
                target_titles = EXCLUDED.target_titles, skills = EXCLUDED.skills,
                years_experience = EXCLUDED.years_experience,
                proof_url = EXCLUDED.proof_url, proof_summary = EXCLUDED.proof_summary,
                embedding = EXCLUDED.embedding, updated_at = NOW()
            """,
            (
                text["name"],
                text["email"] or None,
                text["headline"] or None,
                titles,
                skills,
                years,
                text["proof_url"] or None,
                text["proof_summary"] or None,
                embedding,
            ),
        )

    conn.commit()
    return {"saved": True}
