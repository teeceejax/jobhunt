"""Configuration from environment variables (and an optional ./.env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Read .env from the directory the command is run in. Real env vars take priority.
load_dotenv(Path.cwd() / ".env")

_TRUE = ("1", "true", "yes", "on")


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _int(name: str, default: int) -> int:
    try:
        return int(_str(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None


def _float(name: str, default: float) -> float:
    try:
        return float(_str(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be a number") from None


def _bool(name: str, default: bool) -> bool:
    value = _str(name)
    return value.lower() in _TRUE if value else default


def _env(parser, name, default):
    return field(default_factory=lambda: parser(name, default))


@dataclass
class Config:
    database_url: str = _env(
        _str, "DATABASE_URL", "postgresql://postgres:postgres@localhost:5433/jobhunt"
    )

    # Server
    host: str = _env(_str, "HOST", "127.0.0.1")
    port: int = _env(_int, "PORT", 8080)
    access_token: str = _env(_str, "JOBHUNT_TOKEN", "")
    allow_unauthenticated: bool = _env(_bool, "JOBHUNT_ALLOW_UNAUTHENTICATED", False)
    allowed_hosts: str = _env(_str, "ALLOWED_HOSTS", "")  # extra Host names, comma-separated
    sync_interval_minutes: int = _env(_int, "SYNC_INTERVAL_MINUTES", 0)  # 0 = manual only

    # Ingestion
    poll_concurrency: int = _env(_int, "POLL_CONCURRENCY", 5)
    http_timeout: float = _env(_float, "HTTP_TIMEOUT", 20.0)
    user_agent: str = _env(_str, "USER_AGENT", "jobHunt/0.1 (+ATS public feeds)")
    close_guard_ratio: float = _env(_float, "CLOSE_GUARD_RATIO", 0.5)
    close_guard_min_floor: int = _env(_int, "CLOSE_GUARD_MIN_FLOOR", 3)
    repost_window_days: int = _env(_int, "REPOST_WINDOW_DAYS", 90)
    workday_max_jobs: int = _env(_int, "WORKDAY_MAX_JOBS", 200)
    freehire_max_jobs: int = _env(_int, "FREEHIRE_MAX_JOBS", 200)
    workday_concurrency: int = _env(_int, "WORKDAY_CONCURRENCY", 2)
    workday_fetch_details: bool = _env(_bool, "WORKDAY_FETCH_DETAILS", True)

    # Matching
    match_min_score: float = _env(_float, "MATCH_MIN_SCORE", 0.90)
    warm_intro_min_score: float = _env(_float, "WARM_INTRO_MIN_SCORE", 0.42)
    # Shortlist filters, comma-separated. Empty means no filtering.
    title_include: str = _env(_str, "TITLE_INCLUDE", "")
    title_exclude: str = _env(_str, "TITLE_EXCLUDE", "")
    location_include: str = _env(_str, "LOCATION_INCLUDE", "")  # remote roles also pass

    # Notifications
    notify_channel: str = _env(_str, "NOTIFY_CHANNEL", "console")  # console | email | slack
    slack_webhook_url: str = _env(_str, "SLACK_WEBHOOK_URL", "")
    smtp_url: str = _env(_str, "SMTP_URL", "")
    notify_from: str = _env(_str, "NOTIFY_FROM", "jobhunt@localhost")
    notify_to: str = _env(_str, "NOTIFY_TO", "")  # defaults to the profile email
    outbox_dir: str = _env(_str, "OUTBOX_DIR", "outbox")
    public_base_url: str = _env(_str, "PUBLIC_BASE_URL", "http://localhost:8080")
    auto_dispatch: bool = _env(_bool, "AUTO_DISPATCH", True)

    # Importers
    github_token: str = field(default_factory=lambda: _str("GITHUB_TOKEN") or _str("GH_TOKEN"))


_config: Config | None = None


def get_config() -> Config:
    global _config
    if _config is None:
        _config = Config()
    return _config
