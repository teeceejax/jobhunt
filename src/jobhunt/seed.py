"""A starter list of public job boards. Edit freely with the CLI."""

from __future__ import annotations

import logging

import psycopg

log = logging.getLogger("jobhunt.seed")

# (name, provider, slug, sector). A board that fails is recorded and never stops a sync.
STARTER_BOARDS: list[tuple[str, str, str, str]] = [
    ("Anthropic", "greenhouse", "anthropic", "AI"),
    ("OpenAI", "ashby", "openai", "AI"),
    ("Perplexity", "ashby", "perplexity", "AI"),
    ("ElevenLabs", "ashby", "elevenlabs", "AI"),
    ("GitLab", "greenhouse", "gitlab", "DevTools"),
    ("MongoDB", "greenhouse", "mongodb", "Infrastructure"),
    ("Datadog", "greenhouse", "datadog", "Infrastructure"),
    ("Cloudflare", "greenhouse", "cloudflare", "Infrastructure"),
    ("Linear", "ashby", "linear", "DevTools"),
    ("Vercel", "greenhouse", "vercel", "DevTools"),
    ("Ramp", "ashby", "ramp", "Fintech"),
    ("Stripe", "greenhouse", "stripe", "Fintech"),
    ("Airtable", "greenhouse", "airtable", "Productivity"),
    ("Dropbox", "greenhouse", "dropbox", "Productivity"),
    ("Notion", "ashby", "notion", "Productivity"),
    ("Figma", "greenhouse", "figma", "Design"),
    ("Spotify", "lever", "spotify", "Consumer"),
    ("Reddit", "greenhouse", "reddit", "Consumer"),
    ("Palantir", "lever", "palantir", "Enterprise"),
    ("Mozilla", "greenhouse", "mozilla", "Civic/Open"),
]


def seed_boards(conn: psycopg.Connection) -> int:
    """Insert starter boards that are missing. Never overrides your own changes."""
    added = 0
    with conn.cursor() as cur:
        for board in STARTER_BOARDS:
            cur.execute(
                "INSERT INTO target_companies (name, ats_provider, slug, sector) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (ats_provider, slug) DO NOTHING",
                board,
            )
            added += cur.rowcount
    conn.commit()
    log.info("Added %d starter board(s)", added)
    return added
