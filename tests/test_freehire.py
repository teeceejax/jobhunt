import asyncio

import httpx
import pytest

from jobhunt.ats.freehire import fetch_freehire, validate_search


def _board(**config):
    return {"id": 7, "slug": "py", "ats_config": {"skills": ["python"], **config}}


def _row(n: int):
    return {
        "public_slug": f"job-{n}",
        "title": f"Engineer {n}",
        "company": "Acme",
        "location": "Berlin, Germany",
        "work_mode": "remote",
        "url": f"https://acme.example/jobs/{n}",
        "description": "<p>Write <b>Go</b></p>",
        "skills": ["go"],
        "experience_level": "senior",
    }


def _run(board, total: int, meta_extra=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(dict(request.url.params))
        offset, limit = int(request.url.params["offset"]), int(request.url.params["limit"])
        rows = [_row(n) for n in range(offset, min(offset + limit, total))]
        return httpx.Response(
            200, json={"data": rows, "meta": {"total": total, **(meta_extra or {})}}
        )

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_freehire(client, board)

    return asyncio.run(go()), calls


def test_maps_fields():
    jobs, _ = _run(_board(), 1)
    job = jobs[0]
    assert job.job_uid == "freehire:py:job-0"
    assert job.department == "Acme"
    assert job.is_remote and job.seniority == "senior" and job.tags == ["go"]
    assert job.description_text == "Write Go"
    assert job.apply_url == "https://acme.example/jobs/0"


def test_searches_by_facets_not_company():
    _, calls = _run(_board(industries=["Fintech"], categories=["backend"], q="payments"), 5)
    assert calls[0]["skills"] == "python"
    assert calls[0]["domains"] == "fintech"
    assert calls[0]["category"] == "backend"
    assert calls[0]["q_fields"] == "title,description"


def test_small_result_is_complete():
    jobs, _ = _run(_board(), 40)
    assert len(jobs) == 40 and jobs.complete


def test_capped_result_is_incomplete_and_pages():
    jobs, calls = _run(_board(max_jobs=150), 5000)
    assert len(jobs) == 150 and not jobs.complete
    assert [c["limit"] for c in calls] == ["100", "50"]


def test_ignored_filter_fails_loudly():
    with pytest.raises(ValueError, match="ignored"):
        _run(_board(), 3, {"ignored_values": {"category": ["nope"]}})


def test_validate_search():
    cfg = validate_search(
        {"skills": "Python, go", "industries": ["fintech"], "work_mode": "remote"}
    )
    assert cfg["skills"] == ["go", "python"] and cfg["industries"] == ["fintech"]
    with pytest.raises(ValueError):
        validate_search({"work_mode": "remote"})  # no skill/industry/category
    with pytest.raises(ValueError):
        validate_search({"skills": "py thon!"})
