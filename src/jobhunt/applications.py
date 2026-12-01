"""Application tracker."""

from __future__ import annotations

from typing import Any

import psycopg

STAGES = (
    "saved",
    "applied",
    "intro_requested",
    "intro_sent",
    "replied",
    "interviewing",
    "offer",
    "rejected",
    "withdrawn",
)


def list_applications(conn: psycopg.Connection) -> list[dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.id, a.job_uid, a.stage, a.notes, a.created_at, a.updated_at,
                   j.title, j.apply_url, j.location, j.status AS job_status, c.name AS company
            FROM applications a
            JOIN jobs j ON j.job_uid = a.job_uid
            JOIN target_companies c ON c.id = j.company_id
            ORDER BY a.updated_at DESC
            """
        )
        return cur.fetchall()


def track(conn: psycopg.Connection, job_uid: str, stage: str, notes: str = "") -> dict | None:
    """Create or move a tracked application. Returns None if the job doesn't exist."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO applications (job_uid, stage, notes)
            SELECT job_uid, %s, %s FROM jobs WHERE job_uid = %s
            ON CONFLICT (job_uid) DO UPDATE SET
                stage = EXCLUDED.stage,
                notes = COALESCE(NULLIF(EXCLUDED.notes, ''), applications.notes),
                updated_at = NOW()
            RETURNING id, job_uid, stage, notes, updated_at
            """,
            (stage, notes, job_uid),
        )
        return cur.fetchone()


def update_application(
    conn: psycopg.Connection, app_id: int, stage: str | None, notes: str | None
) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE applications SET stage = COALESCE(%s, stage), notes = COALESCE(%s, notes),
                   updated_at = NOW()
            WHERE id = %s
            RETURNING id, job_uid, stage, notes, updated_at
            """,
            (stage, notes, app_id),
        )
        return cur.fetchone()
