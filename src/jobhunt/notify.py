"""Alert outbox: idempotent enqueue, then delivery to console, email or Slack."""

from __future__ import annotations

import json
import logging
import smtplib
import ssl
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
import psycopg

from .config import Config, get_config
from .db import connect

log = logging.getLogger("jobhunt.notify")

_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def enqueue_alert(
    conn: psycopg.Connection,
    *,
    kind: str,
    body: str,
    subject: str = "",
    channel: str = "console",
    job_uid: str | None = None,
    contact_id: int | None = None,
    dedupe_key: str | None = None,
) -> bool:
    """Insert an alert once. Returns True if it was newly queued."""
    dedupe_key = dedupe_key or f"{kind}:{job_uid or '-'}:{contact_id or '-'}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO alerts (kind, job_uid, contact_id, channel, subject, body, dedupe_key)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (dedupe_key) DO NOTHING
            RETURNING id
            """,
            (kind, job_uid, contact_id, channel, subject, body, dedupe_key),
        )
        return cur.fetchone() is not None


def dispatch_pending(cfg: Config | None = None) -> int:
    """Deliver queued alerts. Safe to run from several processes at once."""
    cfg = cfg or get_config()
    sent = 0
    with connect(cfg) as conn:
        while True:
            with conn.cursor() as cur:
                # Claim one row at a time so nothing is delivered twice.
                cur.execute(
                    "SELECT * FROM alerts WHERE status = 'queued' ORDER BY id "
                    "LIMIT 1 FOR UPDATE SKIP LOCKED"
                )
                row = cur.fetchone()
                if not row:
                    break
                status, error = _deliver(row, cfg)
                cur.execute(
                    "UPDATE alerts SET status = %s, "
                    "sent_at = CASE WHEN %s = 'sent' THEN NOW() END WHERE id = %s",
                    (status, status, row["id"]),
                )
            conn.commit()
            if status == "sent":
                sent += 1
            elif error:
                log.warning("Alert %s %s (%s): %s", row["id"], status, row["channel"], error)
    return sent


def _deliver(row: dict, cfg: Config) -> tuple[str, str | None]:
    """Return (new status, reason). 'skipped' means the channel isn't configured."""
    channel = row["channel"]
    try:
        if channel == "console":
            log.info("[alert] %s\n%s", row["subject"], row["body"])
            _append_file(cfg.outbox_dir, row)
        elif channel == "slack":
            if not cfg.slack_webhook_url:
                return "skipped", "SLACK_WEBHOOK_URL not set"
            _send_slack(cfg.slack_webhook_url, row["subject"] or "", row["body"])
        elif channel == "email":
            if not cfg.smtp_url:
                return "skipped", "SMTP_URL not set"
            recipient = cfg.notify_to or _profile_email(cfg)
            if not recipient:
                return "skipped", "set NOTIFY_TO or add an email to your profile"
            _send_email(cfg, recipient, row["subject"], row["body"])
        else:
            return "failed", f"unknown channel '{channel}'"
    except Exception as exc:  # noqa: BLE001
        # Exception text can include the webhook URL, which is a secret.
        message = str(exc)
        if cfg.slack_webhook_url:
            message = message.replace(cfg.slack_webhook_url, "<webhook>")
        return "failed", message
    return "sent", None


def _profile_email(cfg: Config) -> str | None:
    with connect(cfg) as conn:
        row = conn.execute("SELECT email FROM profile").fetchone()
    return row["email"] if row else None


def _append_file(outbox_dir: str, row: dict) -> None:
    path = Path(outbox_dir)
    path.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(UTC).isoformat(),
        **{k: row[k] for k in ("kind", "subject", "body", "job_uid", "contact_id")},
    }
    with (path / "alerts.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _send_slack(webhook: str, subject: str, body: str) -> None:
    # Job titles come from third-party feeds: escape Slack's control characters.
    text = f"*{subject}*\n{body}".replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    resp = httpx.post(webhook, json={"text": text}, timeout=10)
    if resp.status_code >= 300:
        raise RuntimeError(f"slack returned {resp.status_code}")


def _send_email(cfg: Config, recipient: str, subject: str | None, body: str) -> None:
    """SMTP_URL: smtp://user:pass@host:587 (STARTTLS) or smtps://user:pass@host:465.

    Special characters in the user or password must be percent-encoded. Unencrypted
    delivery is only allowed to a server on this machine.
    """
    url = urlparse(cfg.smtp_url)
    if url.scheme not in ("smtp", "smtps") or not url.hostname:
        raise ValueError("SMTP_URL must look like smtp://user:pass@host:587")
    msg = EmailMessage()
    msg["From"] = cfg.notify_from
    msg["To"] = recipient
    msg["Subject"] = " ".join((subject or "jobHunt alert").split())
    msg.set_content(body)

    context = ssl.create_default_context()
    if url.scheme == "smtps":
        server = smtplib.SMTP_SSL(url.hostname, url.port or 465, timeout=15, context=context)
    else:
        server = smtplib.SMTP(url.hostname, url.port or 587, timeout=15)
    with server as smtp:
        if url.scheme == "smtp":
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=context)
            elif url.hostname not in _LOOPBACK:
                raise RuntimeError("SMTP server does not offer STARTTLS; refusing to send")
        if url.username:
            smtp.login(unquote(url.username), unquote(url.password or ""))
        smtp.send_message(msg)
