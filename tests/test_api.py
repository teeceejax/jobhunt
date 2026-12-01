from conftest import make_company, make_job

from jobhunt.config import get_config
from jobhunt.embedding import Embedder
from jobhunt.ingest import reconcile


def _seed_job(db):
    cfg = get_config()
    emb = Embedder()
    company = make_company(db, slug="acme")
    job = make_job(
        company,
        "42",
        "Backend Engineer",
        salary_min=150000,
        salary_max=180000,
        tags=["go", "postgres"],
    )
    reconcile(db, company, [job], cfg, emb)
    return job


def test_health_and_stats(db, client):
    _seed_job(db)
    assert client.get("/api/health").json() == {"status": "ok"}
    stats = client.get("/api/stats").json()
    assert stats["jobs"]["open"] == 1


def test_list_jobs_and_filters(db, client):
    _seed_job(db)
    r = client.get("/api/jobs").json()
    assert r["total"] == 1
    assert r["jobs"][0]["title"] == "Backend Engineer"

    # Filter by company slug.
    r = client.get("/api/jobs", params={"company": "acme"}).json()
    assert r["total"] == 1
    r = client.get("/api/jobs", params={"company": "nope"}).json()
    assert r["total"] == 0

    # Search.
    r = client.get("/api/jobs", params={"q": "postgres"}).json()
    assert r["total"] == 1


def test_job_detail(db, client):
    job = _seed_job(db)
    r = client.get(f"/api/jobs/{job.job_uid}")
    assert r.status_code == 200
    assert r.json()["title"] == "Backend Engineer"
    assert client.get("/api/jobs/nope").status_code == 404


def test_status_filter_all_includes_closed(db, client):
    _seed_job(db)
    db.execute("UPDATE jobs SET status = 'closed'")
    db.commit()
    assert client.get("/api/jobs").json()["total"] == 0
    assert client.get("/api/jobs", params={"status": "all"}).json()["total"] == 1
    assert client.get("/api/jobs", params={"status": "bogus"}).status_code == 422


def test_search_treats_wildcards_literally(db, client):
    _seed_job(db)
    assert client.get("/api/jobs", params={"q": "%"}).json()["total"] == 0


def test_pages_and_assets_are_served(db, client):
    for path in ("/", "/me", "/profile", "/companies", "/contacts"):
        r = client.get(path)
        assert r.status_code == 200 and "common.js" in r.text, path
    assert client.get("/static/app.css").status_code == 200


def test_add_and_remove_company(db, client, monkeypatch):
    found = {"name": "Acme", "provider": "lever", "slug": "acme", "job_count": 3}
    monkeypatch.setattr("jobhunt.server.detect_board", lambda url, name=None: found)
    assert client.post("/api/companies", json={"url": "acme.test"}).status_code == 201
    company = client.get("/api/companies").json()["companies"][0]
    assert company["active"] is True
    assert client.delete(f"/api/companies/{company['id']}").status_code == 200
    assert client.get("/api/companies").json()["companies"][0]["active"] is False
    assert client.delete(f"/api/companies/{company['id']}").status_code == 404


def test_unreadable_board_is_not_added(db, client, monkeypatch):
    found = {"name": "Gone", "provider": "lever", "slug": "gone", "job_count": None}
    monkeypatch.setattr("jobhunt.server.detect_board", lambda url, name=None: found)
    assert client.post("/api/companies", json={"url": "gone.test"}).status_code == 400
    assert client.get("/api/companies").json()["companies"] == []
