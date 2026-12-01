import pytest
from conftest import make_company, make_job, make_profile

from jobhunt.config import Config, get_config
from jobhunt.contacts import resolve_contact
from jobhunt.embedding import Embedder
from jobhunt.ingest import reconcile
from jobhunt.matching import enqueue_for_jobs, intro_draft, matches
from jobhunt.profile import ProfileError, get_profile, save_profile

ML_JOB = {"description_text": "We build LLMs in Python and PyTorch.", "tags": ["ml", "llm"]}


def _open_job(db, company, external_id="9", title="Machine Learning Engineer"):
    job = make_job(company, external_id, title, **ML_JOB)
    existing = db.execute("SELECT * FROM jobs WHERE company_id = %s", (company["id"],)).fetchall()
    others = [make_job(company, r["external_id"], r["title"], **ML_JOB) for r in existing]
    reconcile(db, company, [*others, job], get_config(), Embedder())
    return job


def _kinds(db):
    return sorted(r["kind"] for r in db.execute("SELECT kind FROM alerts").fetchall())


def test_no_profile_means_no_matches(db):
    job = _open_job(db, make_company(db))
    assert matches(db) == []
    assert enqueue_for_jobs(db, [job.job_uid], get_config()) == 0


def test_match_alerts_once(db):
    company = make_company(db)
    make_profile(db)
    job = _open_job(db, company)
    assert enqueue_for_jobs(db, [job.job_uid], get_config()) == 1
    enqueue_for_jobs(db, [job.job_uid], get_config())
    assert _kinds(db) == ["job_match"]


def test_contact_at_company_adds_warm_intro_and_draft(db):
    company = make_company(db, slug="stripe", name="Stripe")
    make_profile(db)
    job = _open_job(db, company)
    assert intro_draft(db, job.job_uid)["available"] is False

    resolve_contact(db, name="Riley Chen", company="Stripe")
    cfg = Config(warm_intro_min_score=0.2)
    enqueue_for_jobs(db, [job.job_uid], cfg)
    assert _kinds(db) == ["job_match", "warm_intro"]

    draft = intro_draft(db, job.job_uid)
    assert draft["available"] is True
    assert "Hi Riley Chen" in draft["draft"]
    assert draft["draft"].endswith("Maya")
    assert matches(db)[0]["has_connector"] is True


def test_focus_companies_limit_matches(db):
    stripe = make_company(db, slug="stripe", name="Stripe")
    other = make_company(db, slug="otherco", name="Other Co")
    _open_job(db, stripe)
    skipped = _open_job(db, other)
    make_profile(db, focus_companies=["Stripe"])
    assert [m["company"] for m in matches(db)] == ["Stripe"]
    assert enqueue_for_jobs(db, [skipped.job_uid], get_config()) == 0


def test_focus_matches_are_found_behind_many_better_ones(db):
    """Regression: focus filtering used to happen after a global top-N cut."""
    big = make_company(db, slug="bigco", name="Big Co")
    reconcile(
        db,
        big,
        [make_job(big, str(i), "Machine Learning Engineer", **ML_JOB) for i in range(150)],
        get_config(),
        Embedder(),
    )
    small = make_company(db, slug="smallco", name="Small Co")
    _open_job(db, small, title="Learning Engineer")
    make_profile(db, focus_companies=["Small Co"])
    assert [m["company"] for m in matches(db)] == ["Small Co"]


def test_matches_are_ranked_and_skip_removed_boards(db):
    company = make_company(db)
    make_profile(db)
    _open_job(db, company, "1", "Machine Learning Engineer")
    _open_job(db, company, "2", "Learning Designer")
    scores = [m["score"] for m in matches(db)]
    assert scores == sorted(scores, reverse=True)
    db.execute("UPDATE target_companies SET active = FALSE")
    assert matches(db) == []


def test_profile_validation_and_replace(db):
    for bad in (
        {"name": ""},
        {"target_titles": []},
        {"skills": []},
        {"proof_url": "javascript:alert(1)"},
        {"email": "nope"},
    ):
        with pytest.raises(ProfileError):
            make_profile(db, **bad)
    make_profile(db)
    make_profile(db, name="Sam")
    assert get_profile(db)["name"] == "Sam"
    assert db.execute("SELECT COUNT(*) AS n FROM profile").fetchone()["n"] == 1


def test_unknown_focus_companies_are_reported(db):
    make_company(db, slug="stripe", name="Stripe")
    result = save_profile(
        db,
        {
            "name": "M",
            "target_titles": ["x"],
            "skills": ["y"],
            "focus_companies": ["Stripe", "Nowhere"],
        },
    )
    assert result["unknown_companies"] == ["Nowhere"]
