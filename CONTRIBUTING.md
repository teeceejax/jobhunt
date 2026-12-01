# Contributing

Bug reports and pull requests are welcome.

## Set up

You need Python 3.11.5+, Docker, and [uv](https://docs.astral.sh/uv/).

```bash
docker compose up -d db
uv sync --extra dev                  # installs the versions in uv.lock
source .venv/bin/activate            # Windows: .venv\Scripts\activate
jobhunt init-db && jobhunt seed
jobhunt serve                        # http://localhost:8080
```

## Before opening a pull request

```bash
ruff check src tests                 # includes security rules
ruff format --check src tests
pytest
```

If you change dependencies in `pyproject.toml`, run `uv lock` and commit
`uv.lock`.

CI also audits dependencies (pip-audit), scans history for secrets (Gitleaks)
and the container image (Trivy), and runs CodeQL on the public repository. The
Gitleaks and Trivy versions are pinned in `.github/workflows/ci.yml` and are
updated by hand.

Tests use the `jobhunt_test` database on `localhost:5433`, creating it if needed
and **emptying it** between tests. Override with `TEST_DATABASE_URL` and
`TEST_ADMIN_URL`. Tests must not call real job boards.

## Guidelines

- Treat job feeds, uploads and imports as untrusted: escape output with `esc()`,
  link only through `safeUrl()`, and bind SQL parameters.
- Keep scripts in `.js` files. The content security policy blocks inline scripts.
- Never include real people's data in code, tests, issues or screenshots.

## Adding a job board provider

1. Add a fetcher in `src/jobhunt/ats/` and register it in `FETCHERS`.
2. Add the provider to `PROVIDERS` in `boards.py`, the CLI choices and the schema
   `CHECK` constraint.
3. Return `FetchedJobs(..., complete=False)` when the feed is capped or partial,
   so open roles aren't wrongly closed.
4. Add detection patterns in `detect.py`, plus tests with sample payloads.
