"""Protection for a server that runs on your own machine.

The app holds your contacts and job search, so "only on localhost" isn't enough on
its own: web pages you visit can send requests to localhost. Three checks apply:

* the Host header must be an expected name (blocks DNS rebinding);
* state-changing requests must come from this app's own pages (blocks CSRF);
* if JOBHUNT_TOKEN is set, every request needs it as an HTTP Basic password.
"""

from __future__ import annotations

import base64
import binascii
import hmac
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from .config import Config, get_config

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_BODY_BYTES = 11 * 1024 * 1024

_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


def _allowed_hosts(cfg: Config) -> set[str]:
    extra = {h.strip().lower() for h in cfg.allowed_hosts.split(",") if h.strip()}
    public = (urlsplit(cfg.public_base_url).hostname or "").lower()
    return set(LOOPBACK_HOSTS) | extra | ({public} if public else set())


def _has_token(request: Request, token: str) -> bool:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic":
        return False
    try:
        password = base64.b64decode(value, validate=True).decode("utf-8").partition(":")[2]
    except (binascii.Error, UnicodeDecodeError):
        return False
    return hmac.compare_digest(password.encode(), token.encode())


def _check(request: Request, cfg: Config) -> Response | None:
    host = request.headers.get("host", "")
    if _hostname(host) not in _allowed_hosts(cfg):
        return JSONResponse(
            {"detail": "unrecognized Host header; add it to ALLOWED_HOSTS"}, status_code=400
        )
    if request.method not in _SAFE_METHODS:
        origin = request.headers.get("origin")
        public = urlsplit(cfg.public_base_url).netloc
        if origin is not None and urlsplit(origin).netloc not in (host, public):
            return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
    # The health check reveals nothing and is used by container tooling.
    if cfg.access_token and request.url.path != "/api/health":
        if not _has_token(request, cfg.access_token):
            return Response(
                "Authentication required",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="jobHunt", charset="UTF-8"'},
            )
    if request.method not in _SAFE_METHODS:
        length = request.headers.get("content-length")
        if length is None and request.headers.get("transfer-encoding"):
            return JSONResponse({"detail": "Content-Length required"}, status_code=411)
        if length and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            return JSONResponse({"detail": "request is too large"}, status_code=413)
    return None


async def security_middleware(request: Request, call_next):
    response = _check(request, get_config()) or await call_next(request)
    response.headers.update(_HEADERS)
    # Make browsers re-check pages and scripts, so an update never runs new HTML with an
    # old cached script. Unchanged files still answer 304 via their ETag.
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


def check_bind(cfg: Config, host: str) -> None:
    """Refuse to expose an unprotected server to the network by accident."""
    if host not in LOOPBACK_HOSTS and not (cfg.access_token or cfg.allow_unauthenticated):
        raise SystemExit(
            f"Refusing to listen on {host} without authentication.\n"
            "Set JOBHUNT_TOKEN to a long random value, or keep HOST=127.0.0.1."
        )
