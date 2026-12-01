import asyncio

import pytest
from conftest import make_company, make_job, make_profile

from jobhunt.ats import FETCHERS
from jobhunt.config import Config, get_config
from jobhunt.embedding import Embedder
from jobhunt.ingest import _SYNC_LOCK_ID, SyncInProgress, reconcile, run_all


def _cfg():
    return get_config()


def test_new_jobs_are_inserted_and_audited(db):
    cfg = _cfg()
    emb = Embedder()
    company = make_company(db)
    jobs = [make_job(company, "1", "Backend Engineer"), make_job(company, "2", "ML Engineer")]

    result = reconcile(db, company, jobs, cfg, emb)
    assert result["stats"]["new"] == 2
    assert result["stats"]["closed"] == 0

    with db.cursor() as cur:
        cur.execute("SELECT status, repost_count FROM jobs ORDER BY external_id")
        rows = cur.fetchall()
        assert [r["status"] for r in rows] == ["open", "open"]
        cur.execute("SELECT event_type FROM job_events ORDER BY id")
        events = [r["event_type"] for r in cur.fetchall()]
        assert events == ["opened", "opened"]


def test_closed_jobs_are_marked(db):
    cfg = _cfg()
    emb = Embedder()
    company = make_company(db)
    reconcile(db, company, [make_job(company, "1"), make_job(company, "2")], cfg, emb)

    # Next run only one of the two remains.
    result = reconcile(db, company, [make_job(company, "1")], cfg, emb)
    assert result["stats"]["closed"] == 1

    with db.cursor() as cur:
        cur.execute(
            "SELECT external_id, status, closed_at IS NOT NULL AS c FROM jobs ORDER BY external_id"
        )
        rows = cur.fetchall()
        by_id = {r["external_id"]: r for r in rows}
        assert by_id["1"]["status"] == "open"
        assert by_id["2"]["status"] == "closed" and by_id["2"]["c"] is True


def test_close_guard_blocks_truncated_fetch(db):
    cfg = _cfg()
    emb = Embedder()
    company = make_company(db)
    # 10 open roles.
    reconcile(db, company, [make_job(company, str(i)) for i in range(10)], cfg, emb)

    # A fetch that drops to 3 (< 0.5 * 10) must NOT close anything.
    result = reconcile(db, company, [make_job(company, str(i)) for i in range(3)], cfg, emb)
    assert result["stats"]["closed"] == 0
    assert result["stats"].get("guard_triggered") is True

    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) n FROM jobs WHERE status='open'")
        assert cur.fetchone()["n"] == 10


def test_empty_fetch_never_closes(db):
    cfg = _cfg()
    emb = Embedder()
    company = make_company(db)
    reconcile(db, company, [make_job(company, "1")], cfg, emb)

    result = reconcile(db, company, [], cfg, emb)
    assert result["stats"]["closed"] == 0

    with db.cursor() as cur:
        cur.execute("SELECT status FROM jobs WHERE external_id='1'")
        assert cur.fetchone()["status"] == "open"


def test_repost_detection_and_reopen(db):
    cfg = _cfg()
    emb = Embedder()
    company = make_company(db)

    # First open, then simulate a prior close directly.
    reconcile(db, company, [make_job(company, "1", "Backend Engineer")], cfg, emb)
    with db.cursor() as cur:
        cur.execute("UPDATE jobs SET status='closed', closed_at=NOW() WHERE external_id='1'")
        db.commit()

    # Reopen the same uid -> reopened + ghost flag.
    result = reconcile(db, company, [make_job(company, "1", "Backend Engineer")], cfg, emb)
    assert result["stats"]["reopened"] == 1
    assert result["stats"]["reposted"] == 1

    with db.cursor() as cur:
        cur.execute("SELECT repost_count, status FROM jobs WHERE external_id='1'")
        row = cur.fetchone()
        assert row["status"] == "open"
        assert row["repost_count"] >= 1


def test_new_uid_same_title_flags_ghost(db):
    cfg = _cfg()
    emb = Embedder()
    company = make_company(db)

    reconcile(db, company, [make_job(company, "1", "Backend Engineer")], cfg, emb)
    with db.cursor() as cur:
        cur.execute("UPDATE jobs SET status='closed', closed_at=NOW() WHERE external_id='1'")
        db.commit()

    # Same title reappears under a new external id.
    result = reconcile(db, company, [make_job(company, "2", "Backend Engineer")], cfg, emb)
    assert result["stats"]["new"] == 1
    assert result["stats"]["reposted"] == 1


def test_list_only_pass_keeps_detail_fields(db):
    """Workday omits details for known roles; salary and description must survive."""
    company = make_company(db)
    full = make_job(company, "1", salary_min=100000, salary_max=120000, currency="USD")
    reconcile(db, company, [full], _cfg(), Embedder())
    reconcile(
        db, company, [make_job(company, "1", description_text="", tags=[])], _cfg(), Embedder()
    )
    row = db.execute("SELECT * FROM jobs").fetchone()
    assert (row["salary_min"], row["currency"]) == (100000, "USD")
    assert row["description_text"] and row["tags"]

    db.execute("UPDATE jobs SET status = 'closed', closed_at = NOW()")
    reconcile(db, company, [make_job(company, "1", description_text="")], _cfg(), Embedder())
    assert db.execute("SELECT description_text FROM jobs").fetchone()["description_text"]


def test_non_web_apply_links_are_dropped(db):
    job = make_job(make_company(db), "1", apply_url="javascript:alert(1)")
    assert job.apply_url == ""


def test_first_sync_is_a_baseline_then_new_roles_alert(db, monkeypatch):
    company = make_company(db)
    make_profile(db, target_titles=["Backend Engineer"], skills=["go", "postgres"])
    feed = [make_job(company, "1")]

    async def fake_fetch(client, board):
        return feed

    monkeypatch.setitem(FETCHERS, "greenhouse", fake_fetch)

    def alerts():
        db.commit()
        return db.execute("SELECT job_uid FROM alerts").fetchall()

    cfg = Config(auto_dispatch=False)
    asyncio.run(run_all(cfg))
    assert alerts() == []

    feed = [make_job(company, "1"), make_job(company, "2", "Senior Backend Engineer")]
    asyncio.run(run_all(cfg))
    assert [a["job_uid"] for a in alerts()] == ["greenhouse:acme:2"]


def test_guarded_sync_is_recorded_as_partial(db, monkeypatch):
    company = make_company(db)
    reconcile(db, company, [make_job(company, str(i)) for i in range(10)], _cfg(), Embedder())

    async def fake_fetch(client, board):
        return [make_job(company, "1")]

    monkeypatch.setitem(FETCHERS, "greenhouse", fake_fetch)
    asyncio.run(run_all(Config(auto_dispatch=False)))
    db.commit()
    assert db.execute("SELECT status FROM sync_runs").fetchone()["status"] == "partial"


def test_only_one_sync_runs_at_a_time(db):
    db.execute("SELECT pg_advisory_lock(%s)", (_SYNC_LOCK_ID,))
    with pytest.raises(SyncInProgress):
        asyncio.run(run_all(_cfg()))
