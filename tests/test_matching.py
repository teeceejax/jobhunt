import pytest
from conftest import make_company, make_job, make_profile

from jobhunt.config import Config, get_config
from jobhunt.contacts import resolve_contact
from jobhunt.embedding import Embedder
from jobhunt.ingest import reconcile
from jobhunt.matching import assess, enqueue_for_jobs, experience_fit, intro_draft, matches
from jobhunt.profile import ProfileError, get_profile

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
        {"years_experience": 99},
        {"years_experience": "lots"},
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


PROFILE = {"skills": ["python", "postgres", "c++", "machine learning"], "years_experience": 7}


def _role(title="Engineer", desc="", tags=(), seniority=None, vec=0.3):
    return {
        "title": title,
        "description_text": desc,
        "tags": list(tags),
        "seniority": seniority,
        "vec_score": vec,
    }


def test_skills_matter_more_than_title():
    asked = _role("Platform Engineer", "Python, Postgres and C++ required", seniority="senior")
    titled = _role("Machine Learning Engineer", "Join our friendly team", seniority="senior")
    a, t = assess(asked, PROFILE), assess(titled, PROFILE)
    assert a["score"] > t["score"]
    assert a["matched_skills"] == ["python", "postgres", "c++"]


def test_skill_match_is_whole_word():
    found = assess(_role(desc="We use pythonic style and postgresql"), PROFILE)["matched_skills"]
    assert found == []
    assert assess(_role(desc="Strong Machine Learning."), PROFILE)["matched_skills"] == [
        "machine learning"
    ]


def test_experience_fit():
    assert experience_fit(_role(seniority="senior"), 7) == 1.0
    assert experience_fit(_role(seniority="principal"), 7) < experience_fit(
        _role(seniority="junior"), 7
    )  # reaching up costs more than reaching down
    assert experience_fit(_role("Staff Engineer"), 7) < 1.0  # level read from the title
    assert experience_fit(_role(), 7) == 0.5  # unknown level is neutral
    assert experience_fit(_role(seniority="senior"), None) == 0.5


def test_profile_years_roundtrip(db):
    make_profile(db, years_experience=7)
    assert get_profile(db)["years_experience"] == 7
    make_profile(db, years_experience=None)
    assert get_profile(db)["years_experience"] is None


def test_default_threshold_is_ninety_percent_and_filters(db, monkeypatch):
    from jobhunt.config import Config

    monkeypatch.delenv("MATCH_MIN_SCORE")
    assert Config().match_min_score == 0.90
    company = make_company(db)
    make_profile(db, skills=["python", "pytorch", "llm", "ml"], years_experience=7)
    _open_job(db, company)
    assert matches(db, Config(match_min_score=0.2))  # a loose cutoff finds it
    assert matches(db, Config(match_min_score=0.99)) == []  # a strict one drops it


def test_strong_match_clears_ninety_percent():
    profile = {
        "skills": ["python", "postgres", "docker", "aws", "sql", "redis", "go", "kafka"],
        "years_experience": 7,
    }
    strong = _role(
        "Backend Engineer",
        "Python Postgres Docker AWS SQL Redis Go Kafka",
        seniority="senior",
        vec=0.05,
    )
    half = _role("Backend Engineer", "Python Postgres Docker AWS", seniority="senior", vec=0.05)
    wrong_level = _role(
        "Backend Engineer",
        "Python Postgres Docker AWS SQL Redis Go Kafka",
        seniority="intern",
        vec=0.05,
    )
    assert assess(strong, profile)["score"] >= 0.90
    assert assess(half, profile)["score"] < 0.90
    assert assess(wrong_level, profile)["score"] < 0.90
