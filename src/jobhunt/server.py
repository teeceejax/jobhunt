"""FastAPI JSON API and the local web app."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .applications import STAGES, list_applications, track, update_application
from .boards import add_board, disable_board, list_boards
from .config import get_config
from .contacts import delete_contact, import_linkedin, list_contacts, resolve_contact
from .db import connection
from .detect import DetectionError, detect_board
from .ingest import SyncInProgress, run_all
from .matching import intro_draft, matches
from .profile import ProfileError, get_profile, save_profile
from .resume import parse_resume_bytes
from .security import security_middleware

log = logging.getLogger("jobhunt.server")

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

_sync_task: asyncio.Task | None = None


def _start_sync(only: str | None = None) -> bool:
    """Start a background sync unless this process is already running one."""
    global _sync_task
    if _sync_task and not _sync_task.done():
        return False

    async def _run() -> None:
        try:
            await run_all(only=only)
        except SyncInProgress as exc:
            log.info("Sync skipped: %s", exc)
        except Exception:  # noqa: BLE001
            log.exception("Sync failed")

    _sync_task = asyncio.create_task(_run())
    return True


@asynccontextmanager
async def _lifespan(_: FastAPI):
    interval = get_config().sync_interval_minutes
    scheduler = None
    if interval > 0:

        async def _every() -> None:
            while True:
                _start_sync()
                await asyncio.sleep(interval * 60)

        scheduler = asyncio.create_task(_every())
        log.info("Automatic sync every %d minute(s)", interval)
    try:
        yield
    finally:
        if scheduler:
            scheduler.cancel()


# The interactive docs load scripts from a CDN, so they're off; /openapi.json remains.
app = FastAPI(
    title="jobHunt", version=__version__, lifespan=_lifespan, docs_url=None, redoc_url=None
)
app.middleware("http")(security_middleware)

Stage = Literal[STAGES]


class ProfileIn(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field("", max_length=320)
    headline: str = Field("", max_length=300)
    target_titles: list[str] = Field(default_factory=list, max_length=50)
    skills: list[str] = Field(default_factory=list, max_length=200)
    proof_url: str = Field("", max_length=2000)
    proof_summary: str = Field("", max_length=2000)
    focus_companies: list[str] | None = Field(None, max_length=500)


class CompanyIn(BaseModel):
    url: str = Field(max_length=2000)
    name: str = Field("", max_length=200)


class ContactIn(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field("", max_length=320)
    company: str = Field("", max_length=200)
    relationship: str = Field("", max_length=200)
    notes: str = Field("", max_length=2000)


class LinkedInIn(BaseModel):
    csv: str = Field(max_length=5_000_000)


class ApplicationIn(BaseModel):
    job_uid: str
    stage: Stage = "applied"
    notes: str = Field("", max_length=5000)


class ApplicationPatch(BaseModel):
    stage: Stage | None = None
    notes: str | None = Field(None, max_length=5000)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT (SELECT COUNT(*) FROM jobs) AS total,
                   (SELECT COUNT(*) FROM jobs WHERE status = 'open') AS open,
                   (SELECT COUNT(*) FROM target_companies WHERE active) AS companies,
                   (SELECT COUNT(*) FROM alerts WHERE status = 'queued') AS queued,
                   (SELECT COUNT(*) FROM profile) AS profiles
            """
        ).fetchone()
    return {
        "jobs": {"total": row["total"], "open": row["open"]},
        "companies": row["companies"],
        "queued_alerts": row["queued"],
        "has_profile": bool(row["profiles"]),
    }


@app.get("/api/jobs")
def list_jobs(
    q: str | None = Query(None, max_length=200),
    company: str | None = Query(None),
    remote: bool | None = Query(None),
    status: Literal["open", "closed", "all"] = Query("open"),
    min_salary: int | None = Query(None, ge=0),
    sort: Literal["newest", "salary", "company"] = Query("newest"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    where = ["TRUE"]
    params: list[Any] = []
    if status != "all":
        where.append("j.status = %s")
        params.append(status)
    if q:
        where.append(
            "(j.title ILIKE %s OR j.description_text ILIKE %s "
            "OR array_to_string(j.tags, ' ') ILIKE %s)"
        )
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params += [f"%{escaped}%"] * 3
    if company:
        where.append("c.slug = %s")
        params.append(company)
    if remote is not None:
        where.append("j.is_remote = %s")
        params.append(remote)
    if min_salary is not None:
        where.append("(j.salary_min >= %s OR j.salary_min IS NULL)")
        params.append(min_salary)

    # Only these fixed fragments are interpolated; every value is a bound parameter.
    order = {
        "newest": "j.first_seen_at DESC",
        "salary": "j.salary_max DESC NULLS LAST",
        "company": "c.name ASC",
    }[sort]
    source = (
        f"FROM jobs j JOIN target_companies c ON c.id = j.company_id WHERE {' AND '.join(where)}"
    )
    with connection() as conn:
        rows = conn.execute(
            f"""
            SELECT j.job_uid, j.title, j.location, j.is_remote, j.salary_min, j.salary_max,
                   j.salary_interval, j.currency, j.department, j.tags, j.apply_url, j.status,
                   j.repost_count, j.first_seen_at, j.last_seen_at, j.closed_at,
                   c.name AS company, c.slug AS company_slug, c.ats_provider
            {source} ORDER BY {order}, j.job_uid LIMIT %s OFFSET %s
            """,
            params + [limit, offset],
        ).fetchall()
        total = conn.execute(f"SELECT COUNT(*) AS n {source}", params).fetchone()["n"]
    return {"total": total, "jobs": rows, "limit": limit, "offset": offset}


@app.get("/api/jobs/{job_uid}")
def job_detail(job_uid: str) -> dict[str, Any]:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT j.job_uid, j.title, j.location, j.is_remote, j.salary_min, j.salary_max,
                   j.currency, j.department, j.employment_type, j.tags, j.apply_url,
                   j.description_text, j.status, j.repost_count, j.first_seen_at, j.closed_at,
                   c.name AS company, c.slug AS company_slug, c.ats_provider
            FROM jobs j JOIN target_companies c ON c.id = j.company_id
            WHERE j.job_uid = %s
            """,
            (job_uid,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "job not found")
    return row


@app.get("/api/companies")
def companies() -> dict[str, Any]:
    with connection() as conn:
        return {"companies": list_boards(conn)}


@app.post("/api/companies", status_code=201)
def create_company(payload: CompanyIn) -> dict[str, Any]:
    """Find the job board behind a careers page and start tracking it."""
    try:
        found = detect_board(payload.url, name=payload.name.strip() or None)
        if found.get("job_count") is None:
            raise HTTPException(400, "found a job board link, but couldn't read its roles")
        with connection() as conn:
            add_board(
                conn, found["name"], found["provider"], found["slug"], config=found.get("config")
            )
    except (DetectionError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {k: found[k] for k in ("name", "provider", "slug", "job_count")}


@app.delete("/api/companies/{company_id}")
def remove_company(company_id: int) -> dict[str, bool]:
    with connection() as conn:
        if not disable_board(conn, company_id):
            raise HTTPException(404, "company not found")
    return {"removed": True}


@app.get("/api/profile")
def read_profile() -> dict[str, Any]:
    with connection() as conn:
        return {"profile": get_profile(conn)}


@app.put("/api/profile")
def write_profile(payload: ProfileIn) -> dict[str, Any]:
    with connection() as conn:
        try:
            return save_profile(conn, payload.model_dump())
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc


@app.post("/api/resume/parse")
def resume_parse(file: UploadFile = File(...)) -> dict[str, Any]:
    """Suggest profile fields from a resume (PDF, DOCX, TXT). Nothing is stored."""
    name = (file.filename or "").lower()
    if not name.endswith((".pdf", ".docx", ".txt")):
        raise HTTPException(400, "unsupported file type: use PDF, DOCX or TXT")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "resume is too large (10 MB max)")
    try:
        return parse_resume_bytes(data, name)
    except Exception as exc:  # noqa: BLE001
        log.warning("Resume parsing failed: %s", exc)
        raise HTTPException(400, "could not read that file") from exc


@app.get("/api/matches")
def read_matches(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    with connection() as conn:
        return {"matches": matches(conn, limit=limit)}


@app.get("/api/intro")
def read_intro(job_uid: str = Query(...)) -> dict[str, Any]:
    with connection() as conn:
        return intro_draft(conn, job_uid)


@app.get("/api/applications")
def read_applications() -> dict[str, Any]:
    with connection() as conn:
        return {"applications": list_applications(conn)}


@app.post("/api/applications")
def create_application(payload: ApplicationIn) -> dict[str, Any]:
    with connection() as conn:
        row = track(conn, payload.job_uid, payload.stage, payload.notes)
    if not row:
        raise HTTPException(404, "job not found")
    return row


@app.patch("/api/applications/{app_id}")
def patch_application(app_id: int, payload: ApplicationPatch) -> dict[str, Any]:
    with connection() as conn:
        row = update_application(conn, app_id, payload.stage, payload.notes)
    if not row:
        raise HTTPException(404, "application not found")
    return row


@app.get("/api/contacts")
def read_contacts(resolved: bool | None = Query(None)) -> dict[str, Any]:
    with connection() as conn:
        return {"contacts": list_contacts(conn, resolved=resolved)}


@app.post("/api/contacts")
def create_contact(payload: ContactIn) -> dict[str, Any]:
    with connection() as conn:
        try:
            return resolve_contact(
                conn,
                **{k: v.strip() or None for k, v in payload.model_dump().items() if k != "name"},
                name=payload.name,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@app.post("/api/contacts/linkedin")
def upload_linkedin(payload: LinkedInIn) -> dict[str, Any]:
    with connection() as conn:
        try:
            result = import_linkedin(conn, payload.csv)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    result.pop("contacts")
    return result


@app.delete("/api/contacts/{contact_id}")
def remove_contact(contact_id: int) -> dict[str, bool]:
    with connection() as conn:
        if not delete_contact(conn, contact_id):
            raise HTTPException(404, "contact not found")
    return {"deleted": True}


@app.get("/api/alerts")
def read_alerts(limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
    return {"alerts": rows}


@app.get("/api/sync/status")
def sync_status() -> dict[str, bool]:
    return {"running": bool(_sync_task and not _sync_task.done())}


@app.post("/api/sync")
async def trigger_sync(only: str | None = Query(None)) -> JSONResponse:
    if not _start_sync(only):
        return JSONResponse({"started": False, "reason": "sync already running"}, status_code=409)
    return JSONResponse({"started": True, "only": only})


# ---------------------------------------------------------------------------
# Web pages
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

_PAGES = {
    "/": "index",
    "/me": "me",
    "/profile": "profile",
    "/companies": "companies",
    "/contacts": "contacts",
}


def _page(name: str):
    def handler() -> FileResponse:
        return FileResponse(WEB_DIR / f"{name}.html")

    return handler


for _route, _name in _PAGES.items():
    app.add_api_route(_route, _page(_name), methods=["GET"], include_in_schema=False)
