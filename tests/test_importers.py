import mailbox

import pytest
from conftest import make_company

from jobhunt.contacts import list_contacts
from jobhunt.importers import (
    _profile_to_suggestion,
    apply_suggestions,
    email_import,
)
from jobhunt.linkedin import parse_linkedin_csv


def test_parse_linkedin_csv_with_preamble():
    text = """Notes:
"When exporting your connection data, you may notice..."

First Name,Last Name,Email Address,Company,Position,Connected On
Jane,Doe,jane@stripe.com,Stripe,Staff Engineer,01 Jan 2020
Bob,Smith,,Acme,CEO,02 Feb 2021
"""
    rows = parse_linkedin_csv(text)
    assert [r["name"] for r in rows] == ["Jane Doe", "Bob Smith"]
    assert rows[0]["company"] == "Stripe"
    assert rows[0]["position"] == "Staff Engineer"
    assert rows[1]["email"] == ""


def test_parse_linkedin_csv_rejects_garbage():
    with pytest.raises(ValueError):
        parse_linkedin_csv("hello,world\n1,2\n")


def test_profile_to_suggestion_resolves_and_strips_at(db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    profile = {
        "login": "jane",
        "name": "Jane Doe",
        "company": "@Stripe",
        "email": "jane@stripe.com",
    }
    s = _profile_to_suggestion(db, profile, "owner/repo")
    assert s.status == "resolved"
    assert s.company_query == "Stripe"
    assert s.relationship == "OSS peer"
    assert s.resolution["resolved"]["slug"] == "stripe"


def test_profile_to_suggestion_skips_no_company(db):
    profile = {"login": "bob", "name": "Bob", "company": None, "email": None}
    assert _profile_to_suggestion(db, profile, "owner/repo") is None


def test_email_import_extracts_corporate_and_skips_free(tmp_path, db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    make_company(db, slug="anthropic", provider="greenhouse", name="Anthropic")

    path = tmp_path / "inbox.mbox"
    mbox = mailbox.mbox(str(path))
    for sender, to in [
        ("Jane Doe <jane@stripe.com>", "me@gmail.com"),
        ("Recruiter <talent@anthropic.com>", "me@gmail.com"),
        ("My Friend <friend@gmail.com>", "me@gmail.com"),
    ]:
        msg = mailbox.mboxMessage()
        msg["From"] = sender
        msg["To"] = to
        msg["Subject"] = "hi"
        msg["Date"] = "Mon, 1 Jan 2024 10:00:00 -0000"
        mbox.add(msg)
    mbox.flush()

    suggestions = email_import(db, path=str(path))
    emails = {s.email for s in suggestions}
    assert "jane@stripe.com" in emails
    assert "talent@anthropic.com" in emails
    assert "friend@gmail.com" not in emails

    resolved = {s.email: s.status for s in suggestions}
    assert resolved["jane@stripe.com"] == "resolved"
    assert resolved["talent@anthropic.com"] == "resolved"


def test_apply_suggestions_writes_contacts(tmp_path, db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    path = tmp_path / "inbox.mbox"
    mbox = mailbox.mbox(str(path))
    msg = mailbox.mboxMessage()
    msg["From"] = "Jane Doe <jane@stripe.com>"
    msg["To"] = "me@gmail.com"
    msg["Subject"] = "hi"
    msg["Date"] = "Mon, 1 Jan 2024 10:00:00 -0000"
    mbox.add(msg)
    mbox.flush()

    suggestions = email_import(db, path=str(path))
    apply_suggestions(db, suggestions)

    rows = list_contacts(db, resolved=True)
    assert len(rows) == 1
    assert rows[0]["company_name"] == "Stripe"
    assert rows[0]["email"] == "jane@stripe.com"
