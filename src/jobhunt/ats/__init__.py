"""ATS adapter registry."""

from __future__ import annotations

from .ashby import fetch_ashby
from .base import FetchedJobs, Fetcher, NormalizedJob, fetch_with_retry, request_with_retry  # noqa: F401
from .freehire import fetch_freehire
from .greenhouse import fetch_greenhouse
from .lever import fetch_lever
from .workday import fetch_workday, parse_workday_url  # noqa: F401

FETCHERS: dict[str, Fetcher] = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "workday": fetch_workday,
    "freehire": fetch_freehire,
}

__all__ = [
    "FETCHERS",
    "FetchedJobs",
    "Fetcher",
    "NormalizedJob",
    "fetch_with_retry",
    "request_with_retry",
    "parse_workday_url",
]
