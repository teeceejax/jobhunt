"""Command-line entrypoint."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from . import __version__
from .config import get_config

log = logging.getLogger("jobhunt")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def cmd_init_db(args) -> int:
    from .db import init_db

    init_db()
    print("Schema applied.")
    return 0


def cmd_seed(args) -> int:
    from .db import connection
    from .seed import seed_boards

    with connection() as conn:
        added = seed_boards(conn)
    print(f"Added {added} starter board(s).")
    return 0


def cmd_boards(args) -> int:
    from .boards import list_boards
    from .db import connection

    with connection() as conn:
        for b in list_boards(conn):
            state = "on" if b["active"] else "off"
            error = f"  last error: {b['last_error']}" if b["last_error"] else ""
            print(
                f"{state:<6} {b['name']:<24} {b['ats_provider']:<11} {b['slug']:<20} "
                f"{b['open_jobs']:>5} open{error}"
            )
    return 0


def _add_board(*args, **kwargs) -> int:
    from .boards import add_board
    from .db import connection

    try:
        with connection() as conn:
            add_board(conn, *args, **kwargs)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    print(f"Added {args[0]} ({args[1]}:{args[2]}).")
    return 0


def cmd_add_company(args) -> int:
    return _add_board(args.name, args.provider, args.slug, sector=args.sector)


def cmd_add_workday(args) -> int:
    from .ats import parse_workday_url

    try:
        wd = parse_workday_url(args.url)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    return _add_board(
        args.name, "workday", args.slug or wd["tenant"], config=wd, sector=args.sector
    )


def cmd_add_search(args) -> int:
    import re

    config = {
        "skills": args.skills,
        "industries": args.industry,
        "categories": args.category,
        "seniority": args.seniority,
        "work_mode": args.work_mode,
        "q": args.text,
        "max_jobs": args.max_jobs,
    }
    slug = args.slug or re.sub(r"[^a-z0-9]+", "-", args.name.lower()).strip("-")[:40]
    return _add_board(args.name, "freehire", slug or "search", config=config, sector=args.sector)


def cmd_remove_company(args) -> int:
    from .boards import remove_board
    from .db import connection

    with connection() as conn:
        count = remove_board(conn, args.slug)
    print(f"Stopped polling {count} board(s)." if count else f"No active board '{args.slug}'.")
    return 0 if count else 2


def cmd_sync(args) -> int:
    from .ingest import SyncInProgress, run_all
    from .notify import dispatch_pending

    try:
        results = asyncio.run(run_all(only=args.only))
    except SyncInProgress as exc:
        print(f"error: {exc}")
        return 1
    n_failed = sum(1 for r in results if "error" in r)
    print(json.dumps(results, indent=2, default=str))
    if args.dispatch:
        print(f"Dispatched {dispatch_pending()} queued alerts.")
    return 1 if results and n_failed == len(results) else 0


def cmd_serve(args) -> int:
    import uvicorn

    from .security import check_bind

    cfg = get_config()
    host = args.host or cfg.host
    check_bind(cfg, host)
    uvicorn.run("jobhunt.server:app", host=host, port=args.port or cfg.port, reload=False)
    return 0


def cmd_dispatch(args) -> int:
    from .notify import dispatch_pending

    print(f"Dispatched {dispatch_pending()} alerts.")
    return 0


def cmd_matches(args) -> int:
    from .db import connection
    from .matching import matches

    with connection() as conn:
        rows = matches(conn, limit=args.limit)
    if not rows:
        print("No matches yet. Set up your profile in the web app, then run: jobhunt sync")
    for m in rows:
        mark = "*" if m["has_connector"] else " "
        print(
            f"{m['score'] * 100:>3.0f}% {mark} {m['title']} @ {m['company']}\n"
            f"       {m['apply_url']}"
        )
    return 0


def cmd_detect_board(args) -> int:
    from .detect import DetectionError, add_detected, detect_board

    try:
        det = detect_board(args.url, name=args.name)
    except DetectionError as exc:
        print(f"Could not detect a board: {exc}")
        return 2

    if args.json:
        print(json.dumps(det, indent=2))
    else:
        count = (
            f"{det['job_count']} open roles"
            if det.get("job_count") is not None
            else "count unknown"
        )
        print(f"Detected: {det['provider']} · slug={det['slug']} · {count} (via {det['source']})")
        print(f"  name: {det['name']}")
        if det.get("config"):
            c = det["config"]
            print(f"  workday: tenant={c['tenant']} host={c['host']} board={c['board']}")
        if det["provider"] == "workday":
            c = det.get("config", {})
            suggested = (
                f'jobhunt add-workday "{det["name"]}" '
                f'"https://{c.get("tenant")}.{c.get("host")}.myworkdayjobs.com/{c.get("board")}"'
            )
        else:
            suggested = f'jobhunt add-company "{det["name"]}" {det["provider"]} {det["slug"]}'
        print(f"Add it with:\n  {suggested}")

    if args.add:
        add_detected(det, sector=args.sector)
        print(f"Added {det['name']} ({det['provider']}:{det['slug']}).")
    return 0


def cmd_parse_resume(args) -> int:
    from pathlib import Path

    from .resume import parse_resume_bytes

    data = Path(args.path).read_bytes()
    print(json.dumps(parse_resume_bytes(data, args.path), indent=2))
    return 0


def cmd_resolve_contact(args) -> int:
    from .contacts import resolve_contact
    from .db import connection

    with connection() as conn:
        result = resolve_contact(
            conn,
            name=args.name,
            email=args.email,
            company=args.company,
            domain=args.domain,
            slug=args.slug,
            relationship=args.relationship,
            notes=args.notes,
        )
    print(json.dumps(result, indent=2, default=str))
    return 0


def cmd_resolve_csv(args) -> int:
    from .contacts import import_csv
    from .db import connection

    with connection() as conn:
        results = import_csv(conn, args.path)
    resolved = sum(1 for r in results if r["status"] == "resolved")
    print(
        f"Processed {len(results)} contacts: {resolved} resolved, "
        f"{len(results) - resolved} unresolved."
    )
    if args.verbose:
        print(json.dumps(results, indent=2, default=str))
    return 0


def cmd_contacts(args) -> int:
    from .contacts import list_contacts
    from .db import connection

    with connection() as conn:
        rows = list_contacts(conn, resolved=args.resolved)
    for r in rows:
        company = r["company_name"] or f"(unresolved: {r['company_guess'] or '—'})"
        rel = r["relationship"] or "—"
        print(f"#{r['id']:<3} {r['name']:<22} {company:<28} [{rel}]")
    return 0


def _print_suggestions(suggestions) -> None:
    for s in suggestions:
        d = s.as_dict()
        company = d["company"]["name"] if d["company"] else "—"
        rel = d["relationship"] or "—"
        print(f"{d['status']:<10} {d['name']:<24} {company:<20} [{rel}]  {d['company_query']}")
    resolved = sum(1 for s in suggestions if s.status == "resolved")
    print(
        f"\n{suggestions.__len__()} suggestions · {resolved} resolved · "
        f"{suggestions.__len__() - resolved} unresolved"
    )


def cmd_import_github(args) -> int:
    from .db import connection
    from .importers import apply_suggestions, github_import

    repos = [r.strip() for r in args.repos.split(",")] if args.repos else None
    with connection() as conn:
        suggestions = github_import(
            conn, repos=repos, user=args.user, token=get_config().github_token, limit=args.limit
        )
    _print_suggestions(suggestions)
    if args.commit:
        with connection() as conn:
            results = apply_suggestions(conn, suggestions)
        print(f"\nCommitted {len(results)} contacts.")
    else:
        print("\n(dry run — pass --commit to write these to the contacts table)")
    return 0


def cmd_import_email(args) -> int:
    from .db import connection
    from .importers import apply_suggestions, email_import

    with connection() as conn:
        suggestions = email_import(conn, path=args.path, min_messages=args.min_messages)
    _print_suggestions(suggestions)
    if args.commit:
        with connection() as conn:
            results = apply_suggestions(conn, suggestions)
        print(f"\nCommitted {len(results)} contacts.")
    else:
        print("\n(dry run — pass --commit to write these to the contacts table)")
    return 0


def cmd_import_linkedin(args) -> int:
    from pathlib import Path

    from .contacts import import_linkedin
    from .db import connection

    text = Path(args.path).read_text(encoding="utf-8", errors="replace")
    try:
        with connection() as conn:
            result = import_linkedin(conn, text, commit=args.commit)
    except ValueError as exc:
        print(f"error: {exc}")
        return 2
    print(
        f"Parsed {result['rows_parsed']} rows · kept {result['kept']} "
        f"(company is tracked) · dropped {result['dropped']}"
    )
    for c in result["contacts"][:25]:
        print(f"  {c['name']:<24} {c['company']}")
    print("\nSaved." if args.commit else "\n(dry run: pass --commit to save)")
    return 0


def cmd_stats(args) -> int:
    from .db import connection

    with connection() as conn:
        row = conn.execute(
            """
            SELECT (SELECT COUNT(*) FROM jobs) AS jobs,
                   (SELECT COUNT(*) FROM jobs WHERE status = 'open') AS open,
                   (SELECT COUNT(*) FROM target_companies WHERE active) AS boards,
                   (SELECT COUNT(*) FROM contacts) AS contacts,
                   (SELECT COUNT(*) FROM alerts WHERE status = 'queued') AS queued
            """
        ).fetchone()
    print(" | ".join(f"{k}={v}" for k, v in row.items()))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jobhunt", description="Your own job-search tracker")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"jobhunt {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def command(name: str, func, help_: str) -> argparse.ArgumentParser:
        parser = sub.add_parser(name, help=help_)
        parser.set_defaults(func=func)
        return parser

    command("init-db", cmd_init_db, "create the database tables")
    command("seed", cmd_seed, "add the starter list of company job boards")
    command("serve", cmd_serve, "run the web app").add_argument("--host")
    sub.choices["serve"].add_argument("--port", type=int)
    s = command("sync", cmd_sync, "poll job boards for new and closed roles")
    s.add_argument("--only", help="restrict to one company slug")
    s.add_argument("--dispatch", action="store_true", help="also deliver queued alerts")
    m = command("matches", cmd_matches, "print your best-fit open roles")
    m.add_argument("--limit", type=int, default=20)
    command("stats", cmd_stats, "print quick counts")
    command("dispatch-alerts", cmd_dispatch, "deliver queued alerts")

    command("boards", cmd_boards, "list company job boards")
    a = command("add-company", cmd_add_company, "add a Greenhouse, Lever or Ashby board")
    a.add_argument("name")
    a.add_argument("provider", choices=["greenhouse", "lever", "ashby"])
    a.add_argument("slug")
    a.add_argument("--sector")
    wd = command("add-workday", cmd_add_workday, "add a Workday board from its careers URL")
    wd.add_argument("name")
    wd.add_argument(
        "url", help="e.g. https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
    )
    wd.add_argument("--slug", help="registry slug (defaults to the tenant)")
    wd.add_argument("--sector")
    fh = command("add-search", cmd_add_search, "track a freehire job search by skill or industry")
    fh.add_argument("name", help="label for this search, e.g. 'Python in fintech'")
    fh.add_argument("--skills", help="comma-separated, any match, e.g. python,go")
    fh.add_argument("--industry", help="comma-separated, e.g. fintech,healthcare")
    fh.add_argument("--category", help="comma-separated, e.g. backend,data_engineering")
    fh.add_argument("--seniority", help="e.g. senior,staff")
    fh.add_argument("--work-mode", help="remote, hybrid or onsite")
    fh.add_argument("--text", help="optional words to match in titles and descriptions")
    fh.add_argument("--slug", help="registry slug (defaults to the name)")
    fh.add_argument("--max-jobs", type=int, help="most roles to pull (default 200)")
    fh.add_argument("--sector")
    command("remove-company", cmd_remove_company, "stop polling a board").add_argument("slug")
    db_ = command("detect-board", cmd_detect_board, "find the job board behind a careers URL")
    db_.add_argument("url", help="e.g. https://example.com/careers")
    db_.add_argument("--name", help="display name")
    db_.add_argument("--sector")
    db_.add_argument("--add", action="store_true", help="add the board once detected")
    db_.add_argument("--json", action="store_true", help="machine-readable output")

    command("parse-resume", cmd_parse_resume, "preview profile fields from a resume").add_argument(
        "path", help="PDF, DOCX, or TXT"
    )

    rc = command("add-contact", cmd_resolve_contact, "add someone you know")
    rc.add_argument("name")
    rc.add_argument("--company", help="company name")
    rc.add_argument("--domain", help="company domain, e.g. stripe.com")
    rc.add_argument("--email", help="their email (the domain is used as a hint)")
    rc.add_argument("--slug", help="exact board slug")
    rc.add_argument("--relationship", help="e.g. 'former colleague'")
    rc.add_argument("--notes")
    command(
        "import-csv", cmd_resolve_csv, "import contacts (name,email,company,relationship)"
    ).add_argument("path")
    ct = command("contacts", cmd_contacts, "list contacts")
    ct.add_argument("--resolved", dest="resolved", action="store_true", default=None)
    ct.add_argument("--unresolved", dest="resolved", action="store_false")
    gh = command("import-github", cmd_import_github, "suggest contacts from repo contributors")
    gh.add_argument("--repos", help="comma-separated owner/repo list")
    gh.add_argument("--user", help="scan this GitHub user's public repos instead")
    gh.add_argument("--limit", type=int, default=20)
    gh.add_argument("--commit", action="store_true", help="save the suggestions")
    em = command("import-email", cmd_import_email, "suggest contacts from a .mbox or .eml archive")
    em.add_argument("path", help="path to an .mbox file or a directory of .eml files")
    em.add_argument("--min-messages", type=int, default=1)
    em.add_argument("--commit", action="store_true", help="save the suggestions")
    li = command("import-linkedin", cmd_import_linkedin, "import LinkedIn Connections.csv")
    li.add_argument("path", help="path to Connections.csv")
    li.add_argument("--commit", action="store_true", help="save the matches")
    return p


def main(argv: list[str] | None = None) -> int:
    import psycopg

    from .db import SchemaError

    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return args.func(args)
    except (SchemaError, psycopg.OperationalError, psycopg.errors.UndefinedTable) as exc:
        print(f"database error: {exc}".strip(), file=sys.stderr)
        print("Is Postgres running, and have you run 'jobhunt init-db'?", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
