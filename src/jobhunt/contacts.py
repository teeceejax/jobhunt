"""Contacts: map the people you know onto the companies you track.

Given a name plus a best guess at their employer (company name, email or domain),
work out whether it is one of your tracked boards and store the contact linked to
it. Nothing is invented and no external directory is queried.
"""

from __future__ import annotations

import csv
import logging
import re
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlparse

import psycopg

from .linkedin import parse_linkedin_csv

log = logging.getLogger("jobhunt.contacts")

_SUFFIXES = (
    "inc",
    "inc.",
    "corp",
    "corp.",
    "llc",
    "ltd",
    "ltd.",
    "co",
    "co.",
    "company",
    "technologies",
    "technology",
    "the",
)
_PUNCT = re.compile(r"[^a-z0-9]+")
_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu"}

# Free/personal mail domains carry no employer signal; ignore them as hints.
_FREE_DOMAINS = {
    "gmail",
    "yahoo",
    "hotmail",
    "outlook",
    "live",
    "icloud",
    "me",
    "mac",
    "protonmail",
    "proton",
    "aol",
    "example",
    "test",
    "mail",
    "fastmail",
    "hey",
    "zoho",
}


def normalize_company_name(raw: str) -> str:
    """Lowercase, strip punctuation/suffixes, collapse whitespace."""
    s = (raw or "").lower()
    s = _PUNCT.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    tokens = [t for t in s.split() if t not in _SUFFIXES]
    return " ".join(tokens)


def extract_domain(value: str) -> str:
    """The organisation label of an email, URL or domain: 'a@mail.stripe.com' -> 'stripe'."""
    value = (value or "").strip().lower()
    if "@" in value:
        value = value.rsplit("@", 1)[1]
    else:
        value = urlparse(value if "://" in value else f"//{value}").hostname or value
    labels = value.strip(".").split(".")
    # Two-part public suffixes such as co.uk or com.au.
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return labels[-3]
    return labels[-2] if len(labels) >= 2 else labels[0]


def similarity(a: str, b: str) -> float:
    """Similarity of two normalized company names, 0..1.

    Deliberately strict: a wrong match attaches a person to the wrong company, so
    partial words ("box" / "dropbox") don't count.
    """
    if not a or not b:
        return 0.0
    if a.replace(" ", "") == b.replace(" ", ""):
        return 1.0
    short, long = sorted((a.split(), b.split()), key=len)
    if long[: len(short)] == short:  # "stripe" / "stripe payments"
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


def _targets(conn: psycopg.Connection) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT id, name, slug, sector FROM target_companies WHERE active")
        return cur.fetchall()


def resolve_company(
    conn: psycopg.Connection,
    *,
    company: str | None = None,
    domain: str | None = None,
    email: str | None = None,
    slug: str | None = None,
    min_score: float = 0.88,
) -> dict[str, Any]:
    """Match a company guess against the tracked boards.

    Hints are tried in order of reliability (email domain, domain, typed name) and
    the first confident match wins. Free-mail domains carry no signal.
    Returns {resolved: row|None, candidates: [...], query: str}.
    """
    targets = _targets(conn)
    if slug:
        wanted = slug.strip().lower()
        found = next((t for t in targets if t["slug"].lower() == wanted), None)
        return {"resolved": found, "candidates": [], "query": slug}

    queries = []
    for hint in (email, domain):
        if hint:
            root = extract_domain(hint)
            if root not in _FREE_DOMAINS:
                queries.append(root)
    if company and normalize_company_name(company):
        queries.append(normalize_company_name(company))

    result: dict[str, Any] = {"resolved": None, "candidates": [], "query": ""}
    for query in queries:
        scored = []
        for t in targets:
            score = max(
                similarity(query, t["slug"].lower()),
                similarity(query, normalize_company_name(t["name"])),
            )
            if score > 0:
                scored.append({**t, "score": round(score, 3)})
        scored.sort(key=lambda x: x["score"], reverse=True)
        result = {"resolved": None, "candidates": scored[:5], "query": query}
        if scored and scored[0]["score"] >= min_score:
            result["resolved"] = scored[0]
            break
    return result


def resolve_contact(
    conn: psycopg.Connection,
    *,
    name: str,
    email: str | None = None,
    company: str | None = None,
    domain: str | None = None,
    slug: str | None = None,
    relationship: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Add or update a person you know, linking them to a tracked board if possible.

    A contact is the same person if the email matches; without an email, if the name
    and employer match.
    """
    name = (name or "").strip()
    if not name:
        raise ValueError("name is required")
    email = (email or "").strip() or None

    res = resolve_company(conn, company=company, domain=domain, email=email, slug=slug)
    company_id = res["resolved"]["id"] if res["resolved"] else None
    guess = company or domain or slug or None

    with conn.cursor() as cur:
        if email:
            cur.execute(
                "SELECT id FROM contacts WHERE lower(email) = lower(%s) ORDER BY id LIMIT 1",
                (email,),
            )
        else:
            cur.execute(
                """
                SELECT id FROM contacts
                WHERE email IS NULL AND lower(name) = lower(%s)
                  AND (company_id = %s OR lower(company_guess) = lower(%s)
                       OR (company_id IS NULL AND company_guess IS NULL))
                ORDER BY id LIMIT 1
                """,
                (name, company_id, guess),
            )
        existing = cur.fetchone()
        if existing:
            contact_id = existing["id"]
            cur.execute(
                """
                UPDATE contacts SET name = %s,
                    company_id = COALESCE(%s, company_id),
                    company_guess = COALESCE(%s, company_guess),
                    relationship = COALESCE(%s, relationship),
                    notes = COALESCE(%s, notes)
                WHERE id = %s
                """,
                (name, company_id, guess, relationship, notes, contact_id),
            )
        else:
            cur.execute(
                """
                INSERT INTO contacts (name, email, company_id, company_guess, relationship, notes)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (name, email, company_id, guess, relationship, notes),
            )
            contact_id = cur.fetchone()["id"]
    conn.commit()

    return {
        "contact_id": contact_id,
        "name": name,
        "status": "resolved" if company_id is not None else "unresolved",
        "company": res["resolved"],
        "query": res["query"],
        "candidates": res["candidates"],
    }


def reresolve_contacts(conn: psycopg.Connection) -> int:
    """Try to link unmatched contacts, e.g. after a new board is added."""
    with conn.cursor() as cur:
        cur.execute("SELECT id, email, company_guess FROM contacts WHERE company_id IS NULL")
        rows = cur.fetchall()
        linked = 0
        for row in rows:
            res = resolve_company(conn, company=row["company_guess"], email=row["email"])
            if res["resolved"]:
                cur.execute(
                    "UPDATE contacts SET company_id = %s WHERE id = %s",
                    (res["resolved"]["id"], row["id"]),
                )
                linked += 1
    return linked


def contacts_at(conn: psycopg.Connection, company_id: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM contacts WHERE company_id = %s ORDER BY id", (company_id,))
        return cur.fetchall()


def delete_contact(conn: psycopg.Connection, contact_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM contacts WHERE id = %s", (contact_id,))
        return cur.rowcount > 0


def import_linkedin(
    conn: psycopg.Connection, csv_text: str, *, commit: bool = True, limit: int = 5000
) -> dict[str, Any]:
    """Import a LinkedIn Connections.csv, keeping only people at tracked companies."""
    rows = parse_linkedin_csv(csv_text)[:limit]
    kept = []
    for r in rows:
        if not r["company"] or not resolve_company(conn, company=r["company"])["resolved"]:
            continue
        notes = " · ".join(
            x
            for x in (r["position"], f"connected {r['connected_on']}" if r["connected_on"] else "")
            if x
        )
        kept.append(
            {
                "name": r["name"],
                "email": r["email"] or None,
                "company": r["company"],
                "notes": notes or None,
            }
        )
    if commit:
        for person in kept:
            resolve_contact(conn, relationship="LinkedIn connection", **person)
    return {
        "rows_parsed": len(rows),
        "kept": len(kept),
        "dropped": len(rows) - len(kept),
        "contacts": kept,
    }


def list_contacts(conn: psycopg.Connection, resolved: bool | None = None) -> list[dict]:
    where = ""
    params: list[Any] = []
    if resolved is True:
        where = "WHERE k.company_id IS NOT NULL"
    elif resolved is False:
        where = "WHERE k.company_id IS NULL"
    with conn.cursor() as cur:
        cur.execute(
            # `where` is one of the fixed strings above, never user input.
            f"""
            SELECT k.id, k.name, k.email, k.company_id, k.company_guess, k.relationship,
                   k.notes, k.created_at,
                   c.name AS company_name, c.slug AS company_slug
            FROM contacts k LEFT JOIN target_companies c ON c.id = k.company_id
            {where}
            ORDER BY k.id
            """,  # noqa: S608
            params,
        )
        return cur.fetchall()


def import_csv(conn: psycopg.Connection, path: str) -> list[dict]:
    """Bulk resolve/upsert from a CSV with columns: name,email,company,relationship."""
    results: list[dict] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            name = (row.get("name") or "").strip()
            if not name:
                continue
            res = resolve_contact(
                conn,
                name=name,
                email=(row.get("email") or "").strip() or None,
                company=(row.get("company") or "").strip() or None,
                relationship=(row.get("relationship") or "").strip() or None,
                notes=(row.get("notes") or "").strip() or None,
            )
            results.append(res)
    return results
