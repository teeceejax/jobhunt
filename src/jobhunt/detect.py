"""Detect a company's ATS provider + slug from a careers URL.

Three strategies, in order:

1. **Direct** — the URL already *is* an ATS board (boards.greenhouse.io/acme,
   jobs.lever.co/acme, jobs.ashbyhq.com/acme, *.wdN.myworkdayjobs.com).
2. **Page scan** — fetch the careers page and look for an embedded ATS board
   (iframe/script links, "apply" links, greenhouse embed `for=` params).
3. **Probe** — derive the likely slug from the domain and try the three public
   JSON feeds (Greenhouse → Lever → Ashby) for a 200.

Workday can only be found via (1) or (2), since its tenant/host/board can't be
guessed from a domain.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .ats.workday import parse_workday_url
from .boards import add_board
from .db import connection
from .normalize import clean_text

UA = "Mozilla/5.0 (compatible; jobHunt-detect/0.1)"


class DetectionError(Exception):
    """Raised when no ATS board could be identified."""


_ATS_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"greenhouse\.io/embed/job_board\?for=([A-Za-z0-9_-]+)", re.I), "greenhouse"),
    (re.compile(r"job-boards\.greenhouse\.io/([A-Za-z0-9_-]+)", re.I), "greenhouse"),
    (re.compile(r"boards\.greenhouse\.io/([A-Za-z0-9_-]+)", re.I), "greenhouse"),
    (re.compile(r"boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)", re.I), "greenhouse"),
    (re.compile(r"api\.lever\.co/v0/postings/([A-Za-z0-9_-]+)", re.I), "lever"),
    (re.compile(r"jobs\.lever\.co/([A-Za-z0-9_-]+)", re.I), "lever"),
    (re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([A-Za-z0-9_.-]+)", re.I), "ashby"),
    (re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)", re.I), "ashby"),
]

_WORKDAY_HTML = re.compile(
    r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^\"'<>\s/?#]+)",
    re.I,
)

_NON_SLUGS = {"embed", "job_board", "v1", "jobs", "job", "api"}


def _require_public_address(request: httpx.Request) -> None:
    """Refuse to fetch addresses on this machine or a private network.

    Runs for every request, including redirects, because the URL comes from user input.
    """
    host = request.url.host
    if request.url.scheme not in ("http", "https"):
        raise DetectionError("only http and https addresses are supported")
    try:
        infos = socket.getaddrinfo(host, request.url.port or 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise DetectionError(f"could not find the website '{host}'") from None
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise DetectionError(f"'{host}' is not a public website")


def _slug_from_host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    host = re.sub(r"^(www|careers|jobs|apply|work|boards|job-boards)\.", "", host)
    parts = host.split(".")
    # Handle co.uk-style suffixes by taking the label before the suffix.
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net") and len(parts[-1]) == 2:
        return parts[-3]
    return parts[0] if parts else ""


def detect_from_url(url: str) -> dict[str, Any] | None:
    """If the URL itself is an ATS board URL, return {provider, slug, config?}."""
    p = urlparse((url or "").strip())
    host = (p.hostname or "").lower()
    path = p.path.strip("/")

    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io") and path:
        return {"provider": "greenhouse", "slug": path.split("/")[0]}
    if host == "jobs.lever.co" and path:
        return {"provider": "lever", "slug": path.split("/")[0]}
    if host == "jobs.ashbyhq.com" and path:
        return {"provider": "ashby", "slug": path.split("/")[0]}
    if "myworkdayjobs.com" in host or "myworkdaysite.com" in host:
        try:
            wd = parse_workday_url(url)
        except ValueError:
            return None
        return {"provider": "workday", "slug": wd["tenant"], "config": wd}
    return None


def detect_from_html(html: str) -> dict[str, Any] | None:
    """Scan a careers page for an embedded ATS board."""
    if not html:
        return None
    wd = _WORKDAY_HTML.search(html)
    if wd:
        tenant, host, board = wd.group(1).lower(), wd.group(2).lower(), wd.group(3)
        return {
            "provider": "workday",
            "slug": tenant,
            "config": {"tenant": tenant, "host": host, "board": board},
        }

    for pattern, provider in _ATS_PATTERNS:
        m = pattern.search(html)
        if m and m.group(1).lower() not in _NON_SLUGS:
            return {"provider": provider, "slug": m.group(1)}
    return None


def _name_from_html(html: str) -> str | None:
    try:
        soup = BeautifulSoup(html, "html.parser")
        title = (soup.title.string if soup.title and soup.title.string else "").strip()
    except Exception:  # noqa: BLE001
        return None
    if not title:
        return None
    # Take the first segment, e.g. "Careers at Figma | Figma" -> "Careers at Figma".
    title = re.split(r"\s*[|·—–]\s*", title)[0]
    title = re.sub(r"(?i)\b(careers?|jobs?|hiring|open roles?|join us|work with us)\b", "", title)
    title = re.sub(r"(?i)^\s*(at|work\s+at|join|jobs\s+at|careers\s+at)\s+", "", title)
    title = re.sub(r"(?i)\s+at$", "", title)
    title = clean_text(title)
    return title or None


def detect_from_page(client: httpx.Client, url: str) -> tuple[dict | None, str]:
    """Fetch a careers page and scan it. Returns (detection, html)."""
    try:
        resp = client.get(url)
        if resp.status_code >= 400:
            return None, ""
        return detect_from_html(resp.text), resp.text
    except httpx.HTTPError:
        return None, ""


def probe_slug(client: httpx.Client, slug: str) -> dict[str, Any] | None:
    """Try the three public JSON feeds with a guessed slug."""
    checks: list[tuple[str, str, Any]] = [
        (
            "greenhouse",
            f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
            lambda d: len(d.get("jobs", [])),
        ),
        (
            "lever",
            f"https://api.lever.co/v0/postings/{slug}?mode=json",
            lambda d: len(d) if isinstance(d, list) else 0,
        ),
        (
            "ashby",
            f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
            lambda d: len(d.get("jobs", [])),
        ),
    ]
    for provider, feed, count in checks:
        try:
            resp = client.get(feed)
            if resp.status_code != 200:
                continue
            data = resp.json()
            return {"provider": provider, "slug": slug, "job_count": count(data), "feed": feed}
        except (httpx.HTTPError, ValueError):
            continue
    return None


def _job_count(client: httpx.Client, det: dict[str, Any]) -> int | None:
    """Verify the detected board by counting its open roles."""
    provider = det["provider"]
    try:
        if provider == "workday":
            cfg = det["config"]
            url = (
                f"https://{cfg['tenant']}.{cfg['host']}.myworkdayjobs.com"
                f"/wday/cxs/{cfg['tenant']}/{cfg['board']}/jobs"
            )
            resp = client.post(
                url,
                json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            return resp.json().get("total")
        if provider == "greenhouse":
            resp = client.get(f"https://boards-api.greenhouse.io/v1/boards/{det['slug']}/jobs")
            resp.raise_for_status()
            return len(resp.json().get("jobs", []))
        if provider == "lever":
            resp = client.get(f"https://api.lever.co/v0/postings/{det['slug']}?mode=json")
            resp.raise_for_status()
            return len(resp.json())
        if provider == "ashby":
            resp = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{det['slug']}")
            resp.raise_for_status()
            return len(resp.json().get("jobs", []))
    except (httpx.HTTPError, ValueError):
        return None
    return None


def detect_board(url: str, name: str | None = None, timeout: float = 15.0) -> dict[str, Any]:
    """Identify the ATS provider + slug for a company careers URL."""
    url = (url or "").strip()
    if not url:
        raise DetectionError("a careers URL is required")
    if "://" not in url:
        url = f"https://{url}"

    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": UA},
        event_hooks={"request": [_require_public_address]},
    ) as client:
        direct = detect_from_url(url)
        if direct:
            count = _job_count(client, direct)
            return _finalize(direct, name, url, "ats-url", count)

        detection, html = detect_from_page(client, url)
        if detection:
            count = _job_count(client, detection)
            return _finalize(detection, name or _name_from_html(html), url, "page", count)

        slug = _slug_from_host(url)
        probed = probe_slug(client, slug) if slug else None
        if probed:
            count = probed.get("job_count")
            return _finalize(probed, name, url, "probe", count)

        raise DetectionError(
            f"no Greenhouse/Lever/Ashby/Workday board found for {url} "
            f"(tried slug '{slug}') — the careers site may be JS-rendered or use "
            f"an unsupported ATS"
        )


def _finalize(
    det: dict[str, Any], name: str | None, url: str, source: str, count: int | None
) -> dict[str, Any]:
    slug = det.get("slug") or ""
    out = {
        "provider": det["provider"],
        "slug": slug,
        "name": name or slug.replace("-", " ").replace("_", " ").title() or slug,
        "job_count": count,
        "source": source,
        "url": url,
    }
    if det.get("config"):
        out["config"] = det["config"]
    return out


def add_detected(det: dict[str, Any], sector: str | None = None) -> None:
    """Add a detected board to the registry."""
    with connection() as conn:
        add_board(
            conn, det["name"], det["provider"], det["slug"], config=det.get("config"), sector=sector
        )
