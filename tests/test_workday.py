import pytest
from conftest import make_company, make_job

from jobhunt.ats import FetchedJobs
from jobhunt.ats.workday import build_job, parse_workday_url
from jobhunt.config import get_config
from jobhunt.embedding import Embedder
from jobhunt.ingest import reconcile


def test_parse_workday_url():
    wd = parse_workday_url("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite")
    assert wd == {"tenant": "nvidia", "host": "wd5", "board": "NVIDIAExternalCareerSite"}


def test_parse_workday_url_with_locale_segment():
    wd = parse_workday_url("https://salesforce.wd12.myworkdayjobs.com/en-US/External_Career_Site")
    assert wd["tenant"] == "salesforce"
    assert wd["host"] == "wd12"
    assert wd["board"] == "External_Career_Site"


def test_parse_workday_url_rejects_non_workday():
    with pytest.raises(ValueError):
        parse_workday_url("https://jobs.lever.co/figma")


def test_build_job_from_listing_and_detail(db):
    company = make_company(db, slug="nvidia", provider="workday", name="NVIDIA")
    posting = {
        "title": "Senior GPU Engineer",
        "externalPath": "/job/US/Senior-GPU-Engineer_JR123",
        "locationsText": "Santa Clara, CA",
        "bulletFields": ["JR123"],
    }
    detail = {
        "location": "Santa Clara, CA",
        "jobDescription": "<p>Build fast things. $200,000 - $250,000 per year.</p>",
        "externalUrl": "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/US/x_JR123",
        "timeType": "Full time",
    }
    job = build_job(company, posting, detail, "nvidia", "wd5", "NVIDIAExternalCareerSite")
    assert job.external_id == "JR123"
    assert job.job_uid == "workday:nvidia:JR123"
    assert job.title == "Senior GPU Engineer"
    assert job.salary_min == 200000 and job.salary_max == 250000
    assert job.employment_type == "Full time"
    assert job.apply_url.startswith("https://nvidia.wd5.myworkdayjobs.com/")


def test_build_job_without_detail_still_works(db):
    company = make_company(db, slug="acme", provider="workday", name="Acme")
    posting = {
        "title": "Analyst",
        "externalPath": "/job/Remote/Analyst_JR9",
        "locationsText": "Remote - US",
        "bulletFields": ["JR9"],
    }
    job = build_job(company, posting, {}, "acme", "wd1", "External")
    assert job.title == "Analyst"
    assert job.is_remote is True
    assert job.external_id == "JR9"


def test_incomplete_feed_skips_closes(db):
    cfg = get_config()
    emb = Embedder()
    company = make_company(db, slug="wd", provider="workday", name="WD")

    jobs = [make_job(company, str(i)) for i in range(10)]
    reconcile(db, company, FetchedJobs(jobs), cfg, emb)

    # A capped feed (complete=False) that omits 8 roles must close nothing.
    result = reconcile(db, company, FetchedJobs(jobs[:2], complete=False), cfg, emb)
    assert result["stats"]["closed"] == 0
    assert result["stats"]["guard_triggered"] is True

    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) n FROM jobs WHERE status='open'")
        assert cur.fetchone()["n"] == 10
