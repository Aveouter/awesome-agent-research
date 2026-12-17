"""T18: persisted research runs and their JSON artifacts."""

VERSION = "0022"
NAME = "0022_research"
SQL = """-- T18: persisted research runs and versioned evidence-package artifacts.
-- The ticket text calls this migration 018; main already uses four-digit ledger
-- prefixes through 0021_claim_verification, so T18 appends 0022_research.
CREATE TABLE research_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL CHECK (trim(schema_version) <> ''),
    question TEXT NOT NULL CHECK (trim(question) <> ''),
    stop_reason TEXT NOT NULL CHECK (stop_reason IN (
        'completed', 'insufficient_evidence', 'budget_exhausted', 'provider_error'
    )),
    corpus_snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX research_runs_created_at_idx ON research_runs (created_at);

CREATE TABLE research_artifacts (
    artifact_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES research_runs (run_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    kind TEXT NOT NULL CHECK (trim(kind) <> ''),
    content TEXT NOT NULL,
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    created_at TEXT NOT NULL,
    UNIQUE (run_id, ordinal)
);

CREATE INDEX research_artifacts_run_id_idx ON research_artifacts (run_id);
"""
