import io

from docx import Document

from jobhunt.resume import extract_text, parse_resume_bytes, parse_resume_text

RESUME = """JANE DOE
Senior Data Engineer
Raleigh, NC | jane.doe@example.com | +1 (919) 555-0100
github.com/janedoe

Experience
Senior Data Engineer, Acme Corp 2020 - Present
- Built pipelines in Python, Spark, and Airflow on AWS.
- Owned Kafka ingestion and dbt models.

Data Engineer, Beta 2017 - 2020
- Postgres, Kubernetes, Terraform on GCP.
"""


def test_parse_resume_text_extracts_core_fields():
    p = parse_resume_text(RESUME)
    assert p["name"] == "Jane Doe"
    assert p["email"] == "jane.doe@example.com"
    assert p["location"] == "Raleigh, NC"
    assert p["headline"] in ("Senior Data Engineer",)
    assert p["links"]["github"] == "https://github.com/janedoe"


def test_parse_resume_text_extracts_skills():
    p = parse_resume_text(RESUME)
    for skill in ("python", "spark", "airflow", "aws", "kafka", "dbt", "postgres", "kubernetes"):
        assert skill in p["skills"], skill


def test_parse_resume_text_suggests_titles_and_years():
    p = parse_resume_text(RESUME)
    assert "Senior Data Engineer" in p["target_titles"]
    assert p["years_experience"] and p["years_experience"] >= 5


def test_parse_resume_flags_scanned_file():
    p = parse_resume_text("a")
    assert any("scanned" in w for w in p["warnings"])


def test_extract_text_plain():
    text = extract_text(RESUME.encode(), "resume.txt")
    assert "jane.doe@example.com" in text and "JANE DOE" in text


def test_extract_text_docx():
    doc = Document()
    doc.add_paragraph("Jane Doe")
    doc.add_paragraph("jane@example.com")
    buf = io.BytesIO()
    doc.save(buf)
    text = extract_text(buf.getvalue(), "resume.docx")
    assert "Jane Doe" in text and "jane@example.com" in text


def test_parse_resume_bytes_end_to_end():
    p = parse_resume_bytes(RESUME.encode(), "resume.txt")
    assert p["name"] == "Jane Doe"
    assert p["characters"] > 100


def test_resume_parse_endpoint(db, client):

    r = client.post(
        "/api/resume/parse",
        files={"file": ("resume.txt", RESUME.encode(), "text/plain")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Jane Doe"
    assert "python" in body["skills"]


def test_links_are_classified_by_hostname():
    text = (
        "Jane Doe\nhttps://notgithub.com/someone\nhttps://www.github.com/janedoe\n"
        "https://uk.linkedin.com/in/janedoe\n"
    )
    links = parse_resume_text(text)["links"]
    assert links["github"] == "https://github.com/janedoe"
    assert links["linkedin"] == "https://linkedin.com/in/janedoe"
    assert links["portfolio"] == "https://notgithub.com/someone"
