import httpx
import pytest

from jobhunt.config import Config
from jobhunt.detect import DetectionError, _require_public_address
from jobhunt.security import check_bind

CONTACT = {"name": "Riley"}


def test_unknown_host_header_is_refused(db, client):
    assert client.get("/api/contacts", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/api/contacts", headers={"host": "127.0.0.1:8080"}).status_code == 200


def test_cross_site_writes_are_refused(db, client):
    for headers in (
        {"origin": "https://evil.example"},
        {"origin": "null"},
        {"sec-fetch-site": "cross-site"},
    ):
        assert client.post("/api/contacts", json=CONTACT, headers=headers).status_code == 403
    ok = client.post("/api/contacts", json=CONTACT, headers={"origin": "http://localhost"})
    assert ok.status_code == 200


def test_token_protects_everything_but_health(db, client, cfg):
    cfg.access_token = "s3cret"
    assert client.get("/api/contacts").status_code == 401
    assert client.get("/").status_code == 401
    assert client.get("/static/common.js").status_code == 401
    assert client.get("/api/contacts", auth=("me", "wrong")).status_code == 401
    assert client.get("/api/contacts", auth=("me", "s3cret")).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_security_headers(db, client):
    headers = client.get("/").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"


def test_oversized_upload_is_refused(db, client):
    big = b"x" * (12 * 1024 * 1024)
    r = client.post("/api/resume/parse", files={"file": ("r.txt", big, "text/plain")})
    assert r.status_code == 413


def test_network_binding_requires_token():
    check_bind(Config(access_token=""), "127.0.0.1")
    check_bind(Config(access_token="t"), "0.0.0.0")
    check_bind(Config(allow_unauthenticated=True), "0.0.0.0")
    with pytest.raises(SystemExit):
        check_bind(Config(access_token="", allow_unauthenticated=False), "0.0.0.0")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost:5432/",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "ftp://example.com/",
    ],
)
def test_board_detection_refuses_private_addresses(url):
    with pytest.raises(DetectionError):
        _require_public_address(httpx.Request("GET", url))
