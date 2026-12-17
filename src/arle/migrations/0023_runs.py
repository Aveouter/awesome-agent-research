"""T22: durable research jobs, stage checkpoints, leases and idempotency."""

VERSION = "0023"
NAME = "0023_runs"
SQL = """-- T22: resumable research jobs with stage checkpoints, leases and idempotency.
-- SQLite cannot alter a CHECK in place, so research_runs and its child
-- research_artifacts are rebuilt together inside this migration transaction.
-- The replacement child references the replacement parent name. ALTER TABLE
-- RENAME then rewrites that reference to the final table name.
-- 0022_research stays byte-for-byte unchanged so its ledger checksum holds.
CREATE TABLE research_runs_t22 (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL CHECK (trim(schema_version) <> ''),
    question TEXT NOT NULL CHECK (trim(question) <> ''),
    stop_reason TEXT NOT NULL CHECK (stop_reason IN (
        'completed', 'insufficient_evidence', 'budget_exhausted',
        'provider_error', 'cancelled'
    )),
    corpus_snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL
);

INSERT INTO research_runs_t22 (
    run_id, schema_version, question, stop_reason, corpus_snapshot, created_at
)
SELECT run_id, schema_version, question, stop_reason, corpus_snapshot, created_at
FROM research_runs;

CREATE TABLE research_artifacts_t22 (
    artifact_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs_t22 (run_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    kind TEXT NOT NULL CHECK (trim(kind) <> ''),
    content TEXT NOT NULL,
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, ordinal)
);

INSERT INTO research_artifacts_t22 (
    artifact_id, run_id, ordinal, kind, content, content_sha256, created_at
)
SELECT artifact_id, run_id, ordinal, kind, content, content_sha256, created_at
FROM research_artifacts;

DROP TABLE research_artifacts;
DROP TABLE research_runs;
ALTER TABLE research_runs_t22 RENAME TO research_runs;
ALTER TABLE research_artifacts_t22 RENAME TO research_artifacts;

CREATE INDEX research_runs_created_at_idx ON research_runs (created_at);
CREATE INDEX research_artifacts_run_id_idx ON research_artifacts (run_id);

-- One durable job per run_id. 'state' is the job state machine; the terminal
-- stop_reason vocabulary extends T18 with cancelled and interrupted.
CREATE TABLE research_jobs (
    run_id TEXT PRIMARY KEY,
    question TEXT NOT NULL CHECK (trim(question) <> ''),
    request_json TEXT NOT NULL,
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    corpus_snapshot_id TEXT NOT NULL CHECK (length(corpus_snapshot_id) = 64),
    idempotency_key TEXT UNIQUE CHECK (
        idempotency_key IS NULL OR trim(idempotency_key) <> ''
    ),
    state TEXT NOT NULL CHECK (state IN (
        'queued', 'running', 'interrupted', 'completed', 'cancelled'
    )),
    stop_reason TEXT CHECK (stop_reason IS NULL OR stop_reason IN (
        'completed', 'insufficient_evidence', 'budget_exhausted',
        'provider_error', 'cancelled', 'interrupted'
    )),
    stop_detail TEXT,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_owner TEXT,
    lease_token TEXT,
    lease_expires_at REAL,
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    error TEXT,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

CREATE INDEX research_jobs_state_idx ON research_jobs (state);

-- Each row is one completed provider-call stage: extract or verify. Rows are
-- append-only in execution ordinal order. Only the lease token holder may add
-- a row, and (run_id, stage, input_sha256) is unique so a replay can return
-- the recorded raw provider output instead of calling the provider again.
CREATE TABLE research_job_stages (
    run_id TEXT NOT NULL REFERENCES research_jobs (run_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    stage TEXT NOT NULL CHECK (stage IN ('extract', 'verify')),
    state TEXT NOT NULL CHECK (state IN ('completed', 'failed')),
    input_sha256 TEXT NOT NULL CHECK (length(input_sha256) = 64),
    output_sha256 TEXT NOT NULL CHECK (length(output_sha256) = 64),
    budget_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK (attempt >= 1),
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, ordinal),
    UNIQUE (run_id, stage, input_sha256)
);

CREATE INDEX research_job_stages_run_id_idx ON research_job_stages (run_id);
"""
