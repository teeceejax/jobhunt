"""Contact importers: turn sources you already own into suggested contacts.

Two importers live here:

* ``github`` — co-contributors on repos you touch → ``OSS peer`` contacts,
  resolved against the target registry via the public GitHub API.
* ``email`` — a local ``.mbox`` export (Google Takeout) or a directory of ``.eml``
  files → corporate-domain senders (recruiters, interviewers, colleagues) resolved
  against the registry.

Both are *suggest* first, *commit* second: they return suggestion records and only
write to the ``contacts`` table when you call ``apply_suggestions`` (the CLI passes
``--commit``). Email parsing is intentionally local — your mailbox never leaves the
machine.
"""

from __future__ import annotations

import logging
import mailbox
from collections.abc import Iterable
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.utils import getaddresses
from pathlib import Path
from typing import Any

import httpx

from .contacts import _FREE_DOMAINS, extract_domain, resolve_company, resolve_contact

log = logging.getLogger("jobhunt.importers")

GITHUB_API = "https://api.github.com"


@dataclass
class Suggestion:
    name: str
    email: str | None
    company_query: str | None  # raw guess used to resolve (domain or name)
    relationship: str | None
    proof_url: str | None
    notes: str | None
    resolution: dict[str, Any] = field(default_factory=dict)  # from resolve_company
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return "resolved" if self.resolution.get("resolved") else "unresolved"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "email": self.email,
            "company_query": self.company_query,
            "relationship": self.relationship,
            "proof_url": self.proof_url,
            "notes": self.notes,
            "status": self.status,
            "company": self.resolution.get("resolved"),
            "candidates": self.resolution.get("candidates", [])[:3],
            "extra": self.extra,
        }


def apply_suggestions(conn, suggestions: Iterable[Suggestion]) -> list[dict]:
    """Persist suggestions as contacts. Returns the resolve_contact results."""
    results = []
    for s in suggestions:
        results.append(
            resolve_contact(
                conn,
                name=s.name,
                email=s.email,
                company=None if (s.company_query and "@" in s.company_query) else s.company_query,
                relationship=s.relationship,
                notes=s.notes,
            )
        )
    return results


# ---------------------------------------------------------------------------
# GitHub importer
# ---------------------------------------------------------------------------
def _github_headers(token: str) -> dict[str, str]:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "jobHunt/0.1"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _gh_get(client: httpx.Client, url: str, token: str) -> dict | list | None:
    resp = client.get(url, headers=_github_headers(token))
    if resp.status_code == 404:
        return None
    if resp.status_code == 403:
        remaining = resp.headers.get("X-RateLimit-Remaining")
        raise RuntimeError(f"GitHub rate limit hit (remaining={remaining}). Set GITHUB_TOKEN.")
    resp.raise_for_status()
    return resp.json()


def _repo_contributors(client: httpx.Client, repo: str, token: str, limit: int) -> list[dict]:
    data = _gh_get(
        client, f"{GITHUB_API}/repos/{repo}/contributors?per_page={limit}&anon=false", token
    )
    return list(data) if isinstance(data, list) else []


def _user_profile(client: httpx.Client, login: str, token: str) -> dict | None:
    data = _gh_get(client, f"{GITHUB_API}/users/{login}", token)
    return data if isinstance(data, dict) else None


def _profile_to_suggestion(conn, profile: dict, repo: str) -> Suggestion | None:
    company_raw = (profile.get("company") or "").strip().lstrip("@")
    if not company_raw:
        return None
    name = (profile.get("name") or profile.get("login") or "").strip()
    res = resolve_company(conn, company=company_raw)
    return Suggestion(
        name=name or profile["login"],
        email=profile.get("email"),
        company_query=company_raw,
        relationship="OSS peer",
        proof_url=f"https://github.com/{repo}",
        notes=f"github:{profile.get('login')} · contributor to {repo}",
        resolution=res,
        extra={"login": profile.get("login"), "company_raw": company_raw},
    )


def github_import(
    conn,
    *,
    repos: list[str] | None = None,
    user: str | None = None,
    token: str = "",
    limit: int = 20,
) -> list[Suggestion]:
    """Collect OSS-peer suggestions from repo contributors (and optionally a user's repos)."""
    if not repos and user:
        repos = _list_user_repos(user, token, limit=10)
    if not repos:
        raise ValueError("provide --repos owner/repo,... or --user <handle>")

    suggestions: list[Suggestion] = []
    seen_logins: set[str] = set()
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        for repo in repos:
            for c in _repo_contributors(client, repo, token, limit):
                login = c.get("login")
                if not login or login in seen_logins:
                    continue
                seen_logins.add(login)
                profile = _user_profile(client, login, token)
                if not profile:
                    continue
                s = _profile_to_suggestion(conn, profile, repo)
                if s:
                    suggestions.append(s)
    return suggestions


def _list_user_repos(user: str, token: str, limit: int) -> list[str]:
    with httpx.Client(timeout=20.0) as client:
        data = _gh_get(
            client, f"{GITHUB_API}/users/{user}/repos?per_page={limit}&sort=pushed", token
        )
        return [r["full_name"] for r in (data or []) if isinstance(r, dict) and r.get("full_name")]


# ---------------------------------------------------------------------------
# Email importer
# ---------------------------------------------------------------------------
def _people_from_message(msg) -> list[tuple[str, str]]:
    """Return [(display_name, email)] from a message's From/To/Cc headers."""
    out: list[tuple[str, str]] = []
    for header in ("From", "To", "Cc"):
        raw = msg.get(header, "")
        if not raw:
            continue
        for name, addr in getaddresses([raw]):
            if addr and "@" in addr:
                out.append((name, addr))
    return out


def _iter_messages(path: str):
    p = Path(path)
    if p.is_dir():
        for f in sorted(p.rglob("*.eml")):
            yield message_from_bytes(f.read_bytes(), policy=policy.default)
    else:
        mbox = mailbox.mbox(path)
        yield from mbox


def email_import(
    conn,
    *,
    path: str,
    min_messages: int = 1,
) -> list[Suggestion]:
    """Mine a local mailbox for corporate-domain senders and resolve them.

    Free-mail domains (gmail/yahoo/…) are skipped — they carry no employer signal.
    Senders are ranked by message count; the count is preserved in notes.
    """
    people: dict[str, dict[str, Any]] = {}
    for msg in _iter_messages(path):
        for name, addr in _people_from_message(msg):
            addr = addr.lower()
            full_domain = addr.rsplit("@", 1)[-1]
            if extract_domain(addr) in _FREE_DOMAINS:
                continue
            entry = people.setdefault(
                addr, {"name": name or addr, "count": 0, "domain": full_domain}
            )
            entry["count"] += 1
            if name and not entry["name"]:
                entry["name"] = name

    ranked = sorted(people.items(), key=lambda kv: kv[1]["count"], reverse=True)
    suggestions: list[Suggestion] = []
    for email, info in ranked:
        if info["count"] < min_messages:
            continue
        res = resolve_company(conn, email=email)
        suggestions.append(
            Suggestion(
                name=info["name"],
                email=email,
                company_query=email,
                relationship=None,  # human fills this during review
                proof_url=None,
                notes=f"{info['count']} message(s) from {info['domain']} in your archive",
                resolution=res,
                extra={"message_count": info["count"], "domain": info["domain"]},
            )
        )
    return suggestions
