"""Resume import: extract text from PDF/DOCX/TXT and propose a candidate profile.

This is deliberately *proposal-first*: parsing resumes is heuristic, so the result
is a draft for the candidate to review and edit, never something inserted silently.
Parsing happens locally — the file never leaves the machine.
"""

from __future__ import annotations

import io
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\(?\d[\d\s().-]{7,}\d)")
# The lookbehind stops "notgithub.com" and "github.com.example" style matches.
GITHUB_RE = re.compile(r"(?<![\w.-])(?:www\.)?github\.com/([A-Za-z0-9_.-]+)", re.I)
LINKEDIN_RE = re.compile(
    r"(?<![\w.-])(?:[a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/([A-Za-z0-9_.-]+)", re.I
)
URL_RE = re.compile(r"https?://[^\s<>()]+", re.I)
LOCATION_RE = re.compile(r"\b([A-Z][a-zA-Z .'-]+),\s*([A-Z]{2}|[A-Z][a-zA-Z]+)\b")
DATE_RANGE_RE = re.compile(
    r"\b(19|20)\d{2}\s*(?:[-–—]|to)\s*((?:19|20)\d{2}|present|current)\b", re.I
)

TITLE_WORDS = {
    "engineer",
    "engineering",
    "developer",
    "manager",
    "director",
    "scientist",
    "analyst",
    "designer",
    "architect",
    "consultant",
    "specialist",
    "recruiter",
    "marketer",
    "accountant",
    "attorney",
    "nurse",
    "dietitian",
    "therapist",
    "coordinator",
    "administrator",
    "lead",
    "head",
    "vp",
    "president",
    "officer",
    "intern",
    "associate",
    "chief",
    "founder",
    "partner",
    "supervisor",
    "technician",
    "researcher",
    "strategist",
    "producer",
    "editor",
    "writer",
    "paralegal",
}

SKILLS = (
    # languages / engineering
    "python",
    "typescript",
    "javascript",
    "java",
    "go",
    "golang",
    "rust",
    "ruby",
    "php",
    "c++",
    "c#",
    ".net",
    "swift",
    "kotlin",
    "scala",
    "r",
    "matlab",
    "sql",
    "bash",
    "html",
    "css",
    "sass",
    # frameworks / libs
    "react",
    "vue",
    "svelte",
    "angular",
    "next.js",
    "node",
    "django",
    "flask",
    "fastapi",
    "rails",
    "spring",
    "graphql",
    "rest",
    "grpc",
    "pytorch",
    "tensorflow",
    "pandas",
    "numpy",
    "scikit-learn",
    "spark",
    "airflow",
    "dbt",
    "kafka",
    # infra / cloud
    "aws",
    "gcp",
    "azure",
    "kubernetes",
    "docker",
    "terraform",
    "ansible",
    "linux",
    "postgres",
    "mysql",
    "mongodb",
    "redis",
    "elasticsearch",
    "snowflake",
    "databricks",
    "bigquery",
    "redshift",
    "supabase",
    # domains / functions
    "machine learning",
    "deep learning",
    "llm",
    "nlp",
    "computer vision",
    "data",
    "analytics",
    "etl",
    "data science",
    "data engineering",
    "security",
    "devops",
    "sre",
    "platform",
    "infrastructure",
    "mobile",
    "ios",
    "android",
    "frontend",
    "backend",
    "full-stack",
    "fullstack",
    "product management",
    "project management",
    "agile",
    "scrum",
    "kanban",
    "salesforce",
    "hubspot",
    "figma",
    "sketch",
    "ux",
    "ui",
    "accessibility",
    "seo",
    "sem",
    "content marketing",
    "email marketing",
    "crm",
    "sales",
    "account management",
    "business development",
    "customer success",
    "recruiting",
    "sourcing",
    "payroll",
    "bookkeeping",
    "quickbooks",
    "excel",
    "financial modeling",
    "budgeting",
    "forecasting",
    "compliance",
    "hipaa",
    "clinical",
    "patient care",
    "nutrition",
    "telehealth",
    "emr",
    "epic",
)


def extract_text(data: bytes, filename: str) -> str:
    """Extract plain text from PDF, DOCX, or plain-text bytes."""
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if name.endswith(".docx"):
        import docx

        document = docx.Document(io.BytesIO(data))
        parts = [p.text for p in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                parts.extend(cell.text for cell in row.cells)
        return "\n".join(parts)
    return data.decode("utf-8", errors="replace")


def _is_profile_site(url: str) -> bool:
    """True for GitHub and LinkedIn links, judged by hostname only."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == d or host.endswith(f".{d}") for d in ("github.com", "linkedin.com"))


def _clean_lines(text: str) -> list[str]:
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return [ln for ln in lines if ln]


def _looks_like_title(line: str) -> bool:
    words = re.findall(r"[A-Za-z+#.]+", line)
    if not words or len(words) > 9:
        return False
    if "@" in line or URL_RE.search(line):
        return False
    if line.endswith(".") and len(words) > 6:
        return False
    low = line.lower()
    return any(re.search(rf"\b{re.escape(w)}\b", low) for w in TITLE_WORDS)


def _find_name(lines: list[str]) -> str | None:
    for ln in lines[:6]:
        if "@" in ln or URL_RE.search(ln) or PHONE_RE.search(ln):
            continue
        candidate = ln.title() if ln.isupper() else ln
        words = candidate.split()
        if 2 <= len(words) <= 4 and all(re.fullmatch(r"[A-Za-z.'-]+", w) for w in words):
            # Avoid a line that's clearly a title (e.g. "Senior Engineer").
            if _looks_like_title(candidate):
                continue
            return " ".join(w.strip(".") for w in words)
    return None


def _find_location(lines: list[str]) -> str | None:
    for ln in lines[:8]:
        m = LOCATION_RE.search(ln)
        if m and m.group(1).strip().lower() not in ("email", "phone"):
            return f"{m.group(1).strip()}, {m.group(2)}"
    return None


def _find_skills(text: str) -> list[str]:
    low = text.lower()
    found = []
    for skill in SKILLS:
        if re.search(rf"(?<![a-z0-9]){re.escape(skill)}(?![a-z0-9])", low):
            found.append(skill)
    # de-dup while preserving the vocabulary order
    return found


def _find_titles(lines: list[str], headline: str | None) -> list[str]:
    titles: list[str] = []
    for ln in lines[:40]:
        if len(titles) >= 3:
            break
        if _looks_like_title(ln):
            # Cut company / dates / separators: "Engineer, Acme 2020 - Present" -> "Engineer"
            cleaned = re.split(r"\s*[|·—–]\s*|\s*,\s*|\s+[-–—]\s+|\s+at\s+", ln)[0].strip(" -–—")
            words = cleaned.split()
            if len(words) > 6:
                cleaned = " ".join(words[:6])
            if cleaned and cleaned.lower() != (headline or "").lower() and len(cleaned) <= 60:
                titles.append(cleaned)
    if headline and headline not in titles:
        titles.insert(0, headline)
    # de-dup case-insensitively
    seen, out = set(), []
    for t in titles:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:3]


def _years_experience(text: str) -> int | None:
    this_year = datetime.now(UTC).year
    years = []
    for m in DATE_RANGE_RE.finditer(text):
        start = int(m.group(0)[:4])
        end_raw = m.group(2).lower()
        end = this_year if end_raw in ("present", "current") else int(end_raw)
        if 1950 <= start <= this_year and start <= end <= this_year + 1:
            years.append(end - start)
    return max(years) if years else None


def parse_resume_text(text: str) -> dict[str, Any]:
    """Turn resume text into a proposed candidate profile."""
    text = text or ""
    lines = _clean_lines(text)
    warnings: list[str] = []

    if len(text.strip()) < 80:
        warnings.append("very little text extracted — the file may be a scanned image")

    email = EMAIL_RE.search(text)
    phone = PHONE_RE.search(text)

    links: dict[str, str] = {}
    gh = GITHUB_RE.search(text)
    if gh:
        links["github"] = f"https://github.com/{gh.group(1)}"
    li = LINKEDIN_RE.search(text)
    if li:
        links["linkedin"] = f"https://linkedin.com/in/{li.group(1)}"
    for url in URL_RE.findall(text):
        if _is_profile_site(url):
            continue
        # first other URL is treated as a portfolio
        links.setdefault("portfolio", url.rstrip(".,);"))
        break

    name = _find_name(lines)
    if not name:
        warnings.append("could not identify a name")

    headline = None
    for ln in lines[:10]:
        if _looks_like_title(ln) and ln != name:
            headline = ln
            break

    location = _find_location(lines)
    if not location:
        warnings.append("could not identify a location")

    skills = _find_skills(text)
    if not skills:
        warnings.append("no known skills detected — add them manually")

    target_titles = _find_titles(lines, headline)
    years = _years_experience(text)

    return {
        "name": name,
        "email": email.group(0) if email else None,
        "phone": phone.group(0).strip() if phone else None,
        "location": location,
        "headline": headline,
        "target_titles": target_titles,
        "skills": skills,
        "links": links,
        "years_experience": years,
        "warnings": warnings,
    }


def parse_resume_bytes(data: bytes, filename: str) -> dict[str, Any]:
    text = extract_text(data, filename)
    profile = parse_resume_text(text)
    profile["characters"] = len(text)
    return profile
