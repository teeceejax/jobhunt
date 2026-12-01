import pytest
from conftest import make_company

from jobhunt.boards import add_board
from jobhunt.contacts import (
    extract_domain,
    import_csv,
    list_contacts,
    normalize_company_name,
    resolve_company,
    resolve_contact,
)


def test_normalize_company_name():
    assert normalize_company_name("Stripe, Inc.") == "stripe"
    assert normalize_company_name("The Mozilla Corporation") == "mozilla corporation"


def test_extract_domain():
    assert extract_domain("jordan@cloudflare.com") == "cloudflare"
    assert extract_domain("https://stripe.com/jobs") == "stripe"
    assert extract_domain("linear.app") == "linear"


def test_resolve_by_slug(db):
    make_company(db, slug="cloudflare", provider="greenhouse", name="Cloudflare")
    res = resolve_company(db, slug="cloudflare")
    assert res["resolved"]["slug"] == "cloudflare"


def test_resolve_by_fuzzy_name(db):
    make_company(db, slug="cloudflare", provider="greenhouse", name="Cloudflare")
    res = resolve_company(db, company="Cloudflare, Inc.")
    assert res["resolved"]["slug"] == "cloudflare"
    assert res["resolved"]["score"] >= 0.55


def test_resolve_by_email_domain(db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    res = resolve_company(db, email="riley@stripe.com")
    assert res["resolved"]["slug"] == "stripe"


def test_resolve_unmatched_returns_candidates(db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    res = resolve_company(db, company="Totally Unknown Co")
    assert res["resolved"] is None


def test_resolve_contact_resolved(db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    result = resolve_contact(
        db, name="Riley Chen", email="riley@stripe.com", relationship="former colleague"
    )
    assert result["status"] == "resolved"
    assert result["company"]["slug"] == "stripe"

    rows = list_contacts(db)
    assert len(rows) == 1
    assert rows[0]["company_name"] == "Stripe"


def test_resolve_contact_unresolved(db):
    result = resolve_contact(db, name="Casey Doe", company="Unknown Startup")
    assert result["status"] == "unresolved"
    rows = list_contacts(db, resolved=False)
    assert len(rows) == 1
    assert rows[0]["company_guess"] == "Unknown Startup"
    assert rows[0]["company_id"] is None


def test_list_contacts_filter(db):
    make_company(db, slug="stripe", provider="greenhouse", name="Stripe")
    resolve_contact(db, name="A", email="a@stripe.com")
    resolve_contact(db, name="B", company="Nope Co")

    assert len(list_contacts(db)) == 2
    assert len(list_contacts(db, resolved=True)) == 1
    assert len(list_contacts(db, resolved=False)) == 1


def test_import_csv(tmp_path, db):
    make_company(db, slug="anthropic", provider="greenhouse", name="Anthropic")
    p = tmp_path / "contacts.csv"
    p.write_text(
        "name,email,company,relationship\n"
        "Jordan Lee,jordan@anthropic.com,,former colleague\n"
        "Sam X,,Cloudflare,OSS peer\n",
        encoding="utf-8",
    )
    results = import_csv(db, str(p))
    assert results[0]["status"] == "resolved"
    assert results[1]["status"] == "unresolved"  # Cloudflare not in this test DB


@pytest.mark.parametrize("guess", ["ai", "box", "lab", "drop"])
def test_partial_words_do_not_match(db, guess):
    for slug, name in (("openai", "OpenAI"), ("dropbox", "Dropbox"), ("gitlab", "GitLab")):
        make_company(db, slug=slug, name=name)
    assert resolve_company(db, company=guess)["resolved"] is None


@pytest.mark.parametrize("guess", ["Open AI", "openai", "OpenAI, Inc.", "OpenAI Research"])
def test_name_variants_match(db, guess):
    make_company(db, slug="openai", name="OpenAI")
    assert resolve_company(db, company=guess)["resolved"]["slug"] == "openai"


def test_subdomains_and_lookalikes():
    assert extract_domain("a@mail.stripe.com") == "stripe"
    assert extract_domain("a@stripe.attacker.example") == "attacker"
    assert extract_domain("a@jobs.acme.co.uk") == "acme"


def test_typed_company_is_used_when_email_domain_is_unknown(db):
    make_company(db, slug="stripe", name="Stripe")
    res = resolve_company(db, email="r@oldjob.example", company="Stripe")
    assert res["resolved"]["slug"] == "stripe"


def test_people_without_email_at_one_company_stay_separate(db):
    """Regression: the second person used to overwrite the first."""
    make_company(db, slug="stripe", name="Stripe")
    for name in ("Riley", "Casey", "Riley"):
        resolve_contact(db, name=name, company="Stripe")
    assert sorted(c["name"] for c in list_contacts(db)) == ["Casey", "Riley"]


def test_adding_a_board_links_waiting_contacts(db):
    resolve_contact(db, name="Casey", company="Acme")
    add_board(db, "Acme", "lever", "acme")
    assert list_contacts(db)[0]["company_name"] == "Acme"


@pytest.mark.parametrize("slug", ["a/b", "a?x=1", "..", ""])
def test_unsafe_board_identifiers_are_rejected(db, slug):
    with pytest.raises(ValueError):
        add_board(db, "Bad", "lever", slug)
