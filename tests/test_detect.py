from jobhunt.detect import _slug_from_host, detect_from_html, detect_from_url


def test_detect_from_url_greenhouse():
    d = detect_from_url("https://boards.greenhouse.io/anthropic")
    assert d == {"provider": "greenhouse", "slug": "anthropic"}


def test_detect_from_url_lever():
    d = detect_from_url("https://jobs.lever.co/palantir")
    assert d == {"provider": "lever", "slug": "palantir"}


def test_detect_from_url_ashby():
    d = detect_from_url("https://jobs.ashbyhq.com/welltheory")
    assert d == {"provider": "ashby", "slug": "welltheory"}


def test_detect_from_url_workday():
    d = detect_from_url("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite")
    assert d["provider"] == "workday"
    assert d["config"] == {"tenant": "nvidia", "host": "wd5", "board": "NVIDIAExternalCareerSite"}


def test_detect_from_url_plain_careers_page():
    assert detect_from_url("https://welltheory.com/careers") is None


def test_detect_from_html_greenhouse_embed():
    html = '<iframe src="https://boards.greenhouse.io/embed/job_board?for=acme&b=1"></iframe>'
    d = detect_from_html(html)
    assert d == {"provider": "greenhouse", "slug": "acme"}


def test_detect_from_html_lever_link():
    html = '<a href="https://jobs.lever.co/figma/123">Apply</a>'
    d = detect_from_html(html)
    assert d == {"provider": "lever", "slug": "figma"}


def test_detect_from_html_ashby_link():
    html = '<script src="https://jobs.ashbyhq.com/welltheory/embed"></script>'
    d = detect_from_html(html)
    assert d == {"provider": "ashby", "slug": "welltheory"}


def test_detect_from_html_workday_link():
    html = '<a href="https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/x">x</a>'
    d = detect_from_html(html)
    assert d["provider"] == "workday"
    assert d["config"]["tenant"] == "nvidia"


def test_detect_from_html_plain_page():
    assert detect_from_html("<html><body>Careers at Acme</body></html>") is None


def test_slug_from_host():
    assert _slug_from_host("https://careers.welltheory.com/") == "welltheory"
    assert _slug_from_host("https://www.figma.com/careers") == "figma"
    assert _slug_from_host("https://acme.co.uk/jobs") == "acme"


def test_lookalike_workday_hosts_are_ignored():
    assert detect_from_url("https://acme.wd5.myworkdayjobs.com.evil.example/Site") is None
    assert detect_from_url("https://evilmyworkdayjobs.com/Site") is None
