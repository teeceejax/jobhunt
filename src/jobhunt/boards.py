"""The registry of job boards that get polled."""

from __future__ import annotations

import re
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .contacts import reresolve_contacts

PROVIDERS = ("greenhouse", "lever", "ashby", "workday", "freehire")
# Slugs and Workday parts are placed into request URLs, so keep them strict.
_SAFE_PART = re.compile(r"[A-Za-z0-9_.-]+")


def add_board(
    conn: psycopg.Connection,
    name: str,
    provider: str,
    slug: str,
    *,
    config: dict[str, str] | None = None,
    sector: str | None = None,
) -> None:
    """Add a board, or re-enable and rename an existing one."""
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider '{provider}'")
    if provider == "freehire":
        from .ats.freehire import validate_search

        config = validate_search(config or {})
        parts = [slug]
    else:
        parts = [slug, *(config or {}).values()]
    for part in parts:
        if not _SAFE_PART.fullmatch(part) or set(part) == {"."}:
            raise ValueError(f"invalid board identifier '{part}'")
    if provider == "workday" and not config:
        raise ValueError("workday boards need a careers URL (use add-workday)")
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO target_companies (name, ats_provider, slug, ats_config, sector)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (ats_provider, slug) DO UPDATE SET
                active = TRUE, name = EXCLUDED.name, ats_config = EXCLUDED.ats_config,
                sector = COALESCE(EXCLUDED.sector, target_companies.sector)
            """,
            (name, provider, slug, Jsonb(config or {}), sector),
        )
    reresolve_contacts(conn)
    conn.commit()


def remove_board(conn: psycopg.Connection, slug: str) -> int:
    """Stop polling a board. Its history is kept. Returns the number disabled."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE target_companies SET active = FALSE, focus = FALSE WHERE slug = %s AND active",
            (slug,),
        )
        count = cur.rowcount
    conn.commit()
    return count


def disable_board(conn: psycopg.Connection, board_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE target_companies SET active = FALSE, focus = FALSE WHERE id = %s AND active",
            (board_id,),
        )
        return cur.rowcount > 0


def list_boards(conn: psycopg.Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.name, c.slug, c.ats_provider, c.sector, c.active, c.focus,
                   c.last_success_at, c.last_error, c.consecutive_failures,
                   COUNT(j.job_uid) FILTER (WHERE j.status = 'open') AS open_jobs
            FROM target_companies c LEFT JOIN jobs j ON j.company_id = c.id
            GROUP BY c.id ORDER BY c.name
            """
        )
        return cur.fetchall()
