"""Parser for LinkedIn's ``Connections.csv`` export."""

from __future__ import annotations

import csv
import io

_LINKEDIN_NOTE_PREFIX = (
    "notes:",
    "when exporting",
    "https://",
    "the export",
    "you may notice",
    "this message",
)


def parse_linkedin_csv(text: str) -> list[dict[str, str]]:
    """Parse a LinkedIn ``Connections.csv`` into rows: name/email/company/position/connected_on.

    LinkedIn prepends a short "Notes:" preamble before the real header row, so we
    scan for the line containing ``First Name`` + ``Last Name`` and parse from there.
    """
    text = (text or "").lstrip("\ufeff")
    lines = text.splitlines()

    header_idx: int | None = None
    for i, line in enumerate(lines):
        low = line.lower().strip()
        if low.startswith(_LINKEDIN_NOTE_PREFIX):
            continue
        if "first name" in low and "last name" in low:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("not a LinkedIn Connections.csv (no 'First Name,Last Name' header)")

    reader = csv.DictReader(io.StringIO("\n".join(lines[header_idx:])))
    rows: list[dict[str, str]] = []
    for raw in reader:
        cleaned = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        name = f"{cleaned.get('First Name', '')} {cleaned.get('Last Name', '')}".strip()
        if not name:
            continue
        rows.append(
            {
                "name": name,
                "email": cleaned.get("Email Address", ""),
                "company": cleaned.get("Company", ""),
                "position": cleaned.get("Position", ""),
                "connected_on": cleaned.get("Connected On", ""),
            }
        )
    return rows
