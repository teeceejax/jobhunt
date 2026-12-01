from conftest import make_company, make_job, make_profile

from jobhunt.config import get_config
from jobhunt.embedding import Embedder
from jobhunt.ingest import reconcile


def test_profile_matches_and_tracker_flow(db, client):
    company = make_company(db)
    job = make_job(company, "9", "Machine Learning Engineer", description_text="Python, LLMs.")
    reconcile(db, company, [job], get_config(), Embedder())

    assert client.get("/api/profile").json() == {"profile": None}
    assert client.get("/api/matches").json() == {"matches": []}
    make_profile(db)

    found = client.get("/api/matches").json()["matches"]
    assert found[0]["job_uid"] == job.job_uid

    created = client.post("/api/applications", json={"job_uid": job.job_uid, "stage": "applied"})
    assert created.status_code == 200
    app_id = created.json()["id"]

    patched = client.patch(f"/api/applications/{app_id}", json={"stage": "interviewing"})
    assert patched.json()["stage"] == "interviewing"
    assert client.get("/api/matches").json()["matches"][0]["application"]["stage"] == "interviewing"
    assert len(client.get("/api/applications").json()["applications"]) == 1

    bad = {"job_uid": job.job_uid, "stage": "nonsense"}
    assert client.post("/api/applications", json=bad).status_code == 422
    assert client.post("/api/applications", json={"job_uid": "nope"}).status_code == 404
    assert client.patch("/api/applications/999", json={"stage": "offer"}).status_code == 404


def test_profile_api(db, client):
    body = {"name": "Maya", "target_titles": ["Engineer"], "skills": ["python"]}
    assert client.put("/api/profile", json=body).status_code == 200
    assert client.get("/api/profile").json()["profile"]["name"] == "Maya"
    assert client.put("/api/profile", json={**body, "skills": []}).status_code == 400


def test_contacts_api(db, client):
    make_company(db, slug="stripe", name="Stripe")
    r = client.post("/api/contacts", json={"name": "Riley", "company": "Stripe"})
    assert r.json()["status"] == "resolved"
    contact_id = r.json()["contact_id"]
    csv_text = "First Name,Last Name,Company\nCasey,Doe,Stripe\nNo,Match,Elsewhere\n"
    summary = client.post("/api/contacts/linkedin", json={"csv": csv_text}).json()
    assert summary == {"rows_parsed": 2, "kept": 1, "dropped": 1}
    assert len(client.get("/api/contacts").json()["contacts"]) == 2
    assert client.delete(f"/api/contacts/{contact_id}").status_code == 200
    assert client.delete(f"/api/contacts/{contact_id}").status_code == 404
    assert client.post("/api/contacts/linkedin", json={"csv": "a,b"}).status_code == 400
