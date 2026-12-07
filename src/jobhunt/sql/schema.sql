-- jobHunt schema (PostgreSQL 16+ with pgvector). Safe to apply repeatedly.

CREATE EXTENSION IF NOT EXISTS vector;

-- The company job boards that are polled.
CREATE TABLE IF NOT EXISTS target_companies (
    id             SERIAL PRIMARY KEY,
    name           TEXT NOT NULL,
    ats_provider   TEXT NOT NULL CHECK (ats_provider IN ('greenhouse', 'lever', 'ashby', 'workday', 'freehire')),
    slug           TEXT NOT NULL,
    ats_config     JSONB NOT NULL DEFAULT '{}'::jsonb,  -- workday: {tenant, host, board}
    sector         TEXT,
    active         BOOLEAN NOT NULL DEFAULT TRUE,
    focus          BOOLEAN NOT NULL DEFAULT FALSE,      -- if any board has focus, matching uses only those
    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_synced_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    last_error     TEXT,
    last_job_count INT NOT NULL DEFAULT 0,
    consecutive_failures INT NOT NULL DEFAULT 0,
    UNIQUE (ats_provider, slug)
);

-- Databases created before freehire existed carry the old, narrower provider list.
ALTER TABLE target_companies DROP CONSTRAINT IF EXISTS target_companies_ats_provider_check;
ALTER TABLE target_companies ADD CONSTRAINT target_companies_ats_provider_check
    CHECK (ats_provider IN ('greenhouse', 'lever', 'ashby', 'workday', 'freehire'));

CREATE TABLE IF NOT EXISTS jobs (
    job_uid         TEXT PRIMARY KEY,          -- e.g. "greenhouse:stripe:6123456"
    company_id      INT NOT NULL REFERENCES target_companies(id) ON DELETE CASCADE,
    external_id     TEXT NOT NULL,
    title           TEXT NOT NULL,
    title_hash      TEXT NOT NULL,             -- sha256(company:normalized_title), for repost tracking
    location        TEXT,
    is_remote       BOOLEAN NOT NULL DEFAULT FALSE,
    salary_min      BIGINT,
    salary_max      BIGINT,
    salary_interval TEXT,
    currency        TEXT,
    department      TEXT,
    employment_type TEXT,
    seniority       TEXT,
    tags            TEXT[],
    apply_url       TEXT NOT NULL,
    description_text TEXT,
    description_hash TEXT,
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    repost_count    INT NOT NULL DEFAULT 0,
    first_seen_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at       TIMESTAMPTZ,
    embedding       vector(512)                -- dimension must match embedding.EMBEDDING_DIM
);

CREATE INDEX IF NOT EXISTS idx_jobs_status     ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_company    ON jobs(company_id);
CREATE INDEX IF NOT EXISTS idx_jobs_title_hash ON jobs(title_hash);
CREATE INDEX IF NOT EXISTS idx_jobs_first_seen ON jobs(first_seen_at DESC);

-- Append-only history of lifecycle transitions.
CREATE TABLE IF NOT EXISTS job_events (
    id          BIGSERIAL PRIMARY KEY,
    job_uid     TEXT NOT NULL REFERENCES jobs(job_uid) ON DELETE CASCADE,
    event_type  TEXT NOT NULL CHECK (event_type IN ('opened', 'closed', 'reopened', 'updated')),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata    JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_job_events_uid ON job_events(job_uid, occurred_at);

-- You. A single row.
-- (years_experience is added below for databases created before it existed.)
CREATE TABLE IF NOT EXISTS profile (
    id             INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    name           TEXT NOT NULL,
    email          TEXT,
    headline       TEXT,
    target_titles  TEXT[] NOT NULL,
    skills         TEXT[] NOT NULL,
    proof_url      TEXT,
    proof_summary  TEXT,
    embedding      vector(512) NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- People you know.
CREATE TABLE IF NOT EXISTS contacts (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    email         TEXT,
    company_id    INT REFERENCES target_companies(id) ON DELETE SET NULL,
    company_guess TEXT,                         -- what was typed, used to re-resolve later
    relationship  TEXT,
    notes         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company_id);

CREATE TABLE IF NOT EXISTS applications (
    id           SERIAL PRIMARY KEY,
    job_uid      TEXT NOT NULL UNIQUE REFERENCES jobs(job_uid) ON DELETE CASCADE,
    stage        TEXT NOT NULL DEFAULT 'applied' CHECK (stage IN (
                     'saved', 'applied', 'intro_requested', 'intro_sent',
                     'replied', 'interviewing', 'offer', 'rejected', 'withdrawn')),
    notes        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Notification outbox.
CREATE TABLE IF NOT EXISTS alerts (
    id           BIGSERIAL PRIMARY KEY,
    kind         TEXT NOT NULL CHECK (kind IN ('job_match', 'warm_intro')),
    job_uid      TEXT REFERENCES jobs(job_uid) ON DELETE SET NULL,
    contact_id   INT REFERENCES contacts(id) ON DELETE SET NULL,
    channel      TEXT NOT NULL DEFAULT 'console',   -- 'console' | 'email' | 'slack'
    subject      TEXT,
    body         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sent', 'failed', 'skipped')),
    dedupe_key   TEXT UNIQUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sent_at      TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status);

CREATE TABLE IF NOT EXISTS sync_runs (
    id             BIGSERIAL PRIMARY KEY,
    company_id     INT NOT NULL REFERENCES target_companies(id) ON DELETE CASCADE,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at    TIMESTAMPTZ,
    fetched_count  INT NOT NULL DEFAULT 0,
    new_count      INT NOT NULL DEFAULT 0,
    updated_count  INT NOT NULL DEFAULT 0,
    closed_count   INT NOT NULL DEFAULT 0,
    repost_count   INT NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'partial', 'failed')),
    error          TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_company ON sync_runs(company_id, started_at DESC);

ALTER TABLE profile ADD COLUMN IF NOT EXISTS years_experience INT;
