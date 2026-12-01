from jobhunt.normalize import (
    clean_html,
    clean_text,
    extract_tags,
    infer_remote,
    parse_salary,
    title_hash,
)


def test_clean_html_strips_tags():
    assert clean_html("<p>Hello <b>world</b></p>") == "Hello world"


def test_clean_text_collapses_whitespace():
    assert clean_text("  a\n\t b  ") == "a b"


def test_title_hash_is_deterministic_and_normalized():
    assert title_hash(1, "Backend Engineer") == title_hash(1, "  backend  engineer ")
    assert title_hash(1, "A") != title_hash(2, "A")


def test_infer_remote():
    assert infer_remote("Remote Backend Engineer", "US") is True
    assert infer_remote("Software Engineer", "Anywhere") is True
    assert infer_remote("Software Engineer", "New York, NY") is False


def test_parse_salary_range():
    lo, hi, cur, interval = parse_salary("Pay: $120,000 - $150,000 per year")
    assert (lo, hi, cur) == (120000, 150000, "USD")
    assert interval == "year"


def test_parse_salary_hourly_annualized():
    lo, hi, _, interval = parse_salary("$50/hr to $60 per hour")
    assert lo == 50 * 2080
    assert hi == 60 * 2080
    assert interval == "year"


def test_parse_salary_k_suffix():
    lo, hi, _, _ = parse_salary("$120k - $150K")
    assert (lo, hi) == (120000, 150000)


def test_extract_tags_finds_known_stack():
    tags = extract_tags(
        "Senior Python Backend Engineer", "We use FastAPI, Postgres and Kubernetes."
    )
    assert "python" in tags
    assert "backend" in tags
    assert "postgres" in tags
    assert "kubernetes" in tags
