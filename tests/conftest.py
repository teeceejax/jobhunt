"""Test fixtures: create an isolated Postgres database and reset state per test."""

from __future__ import annotations

import os

import psycopg
import pytest
from fastapi.testclient import TestClient

TEST_DB = os.getenv(
    "TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/jobhunt_test"
)
_ADMIN_DB = os.getenv("TEST_ADMIN_URL", "postgresql://postgres:postgres@localhost:5433/postgres")

# Force the app to use the test DB before any import of jobhunt.config.
os.environ["DATABASE_URL"] = TEST_DB
for _name in (
    "JOBHUNT_TOKEN",
    "NOTIFY_CHANNEL",
    "SMTP_URL",
    "SLACK_WEBHOOK_URL",
    "NOTIFY_TO",
    "ALLOWED_HOSTS",
    "PUBLIC_BASE_URL",
    "SYNC_INTERVAL_MINUTES",
):
    os.environ[_name] = ""
os.environ["MATCH_MIN_SCORE"] = "0.20"  # the shipped default (0.90) hides most test roles

from jobhunt.config import Config, get_config  # noqa: E402
from jobhunt.db import connect, init_db  # noqa: E402
from jobhunt.profile import save_profile  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database() -> str:
    _ensure_test_db()
    init_db()
    return TEST_DB


def _ensure_test_db() -> None:
    from urllib.parse import urlparse

    target = urlparse(TEST_DB).path.lstrip("/")
    with psycopg.connect(_ADMIN_DB, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target,))
            if not cur.fetchone():
                cur.execute(f'CREATE DATABASE "{target}"')


@pytest.fixture()
def cfg() -> Config:
    # Reset the singleton so env changes are honored.
    import jobhunt.config as mod

    mod._config = None
    return get_config()


@pytest.fixture()
def db(cfg) -> psycopg.Connection:
    """A connection to a freshly-truncated test database."""
    conn = connect(cfg)
    _truncate_all(conn)
    yield conn
    conn.close()


def _truncate_all(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            TRUNCATE applications, job_events, alerts, sync_runs, contacts, profile,
                     jobs, target_companies RESTART IDENTITY CASCADE
            """
        )
    conn.commit()


def make_company(conn: psycopg.Connection, slug="acme", provider="greenhouse", **kw) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO target_companies (name, ats_provider, slug, sector)
            VALUES (%s,%s,%s,%s) RETURNING id, name, ats_provider, slug, sector
            """,
            (kw.get("name", slug.title()), provider, slug, kw.get("sector")),
        )
        conn.commit()
        return cur.fetchone()


@pytest.fixture()
def client(cfg) -> TestClient:
    from jobhunt.server import app

    # "localhost" is an accepted Host header; TestClient's default is not.
    return TestClient(app, base_url="http://localhost")


def make_profile(conn: psycopg.Connection, **overrides) -> dict:
    data = {
        "name": "Maya",
        "email": "maya@example.test",
        "headline": "ML engineer",
        "target_titles": ["Machine Learning Engineer"],
        "skills": ["python", "pytorch", "llm", "ml"],
        "proof_summary": "I shipped an eval pipeline",
        **overrides,
    }
    save_profile(conn, data)
    return data


def make_job(company: dict, external_id="1", title="Backend Engineer", **kw) -> object:
    from jobhunt.ats import NormalizedJob

    j = NormalizedJob(
        ats=company["ats_provider"],
        slug=company["slug"],
        company_id=company["id"],
        external_id=external_id,
        title=title,
        location=kw.get("location", "Remote"),
        is_remote=kw.get("is_remote", True),
        salary_min=kw.get("salary_min"),
        salary_max=kw.get("salary_max"),
        currency=kw.get("currency"),
        apply_url=kw.get("apply_url", f"https://jobs.example/{external_id}"),
        description_text=kw.get("description_text", "Build backend systems in Go and Postgres."),
        tags=kw.get("tags", ["go", "postgres", "backend"]),
    )
    j.finalize()
    return j
