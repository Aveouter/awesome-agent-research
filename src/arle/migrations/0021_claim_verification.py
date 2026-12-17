"""T15: persisted claims, evidence snapshots and independent verification checks."""

VERSION = "0021"
NAME = "0021_claim_verification"
SQL = """-- T15: persisted claims, evidence snapshots and independent verification checks.
-- The ticket calls this migration 015; main already uses four-digit ledger
-- prefixes and T07 import reserves 0020, so T15 uses 0021.
CREATE TABLE claims (
    claim_id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL REFERENCES works (work_id) ON DELETE CASCADE,
    source_claim_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN (
        'author_report', 'observation', 'inference', 'hypothesis'
    )),
    proposition TEXT NOT NULL CHECK (trim(proposition) <> ''),
    scope TEXT NOT NULL,
    fields TEXT NOT NULL,
    assessment TEXT NOT NULL CHECK (assessment IN (
        'supported', 'contradicted', 'mixed', 'insufficient', 'unverified'
    )),
    reason TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    version TEXT NOT NULL
);

CREATE INDEX claims_work_id_idx ON claims (work_id);

-- One immutable snapshot per evidence (passage) id observed during verification.
CREATE TABLE evidence (
    evidence_id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    section TEXT,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    locator TEXT NOT NULL,
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    access_status TEXT NOT NULL CHECK (access_status IN ('accessible', 'inaccessible', 'not_checked')),
    text TEXT NOT NULL CHECK (trim(text) <> ''),
    checked_at TEXT NOT NULL
);

CREATE INDEX evidence_work_id_idx ON evidence (work_id);
CREATE INDEX evidence_version_id_idx ON evidence (version_id);

-- The latest relation and provenance for one cited evidence id of a claim.
CREATE TABLE claim_evidence (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id) ON DELETE CASCADE,
    evidence_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    relation TEXT NOT NULL CHECK (relation IN (
        'supported', 'contradicted', 'insufficient', 'unverified'
    )),
    reason TEXT NOT NULL CHECK (trim(reason) <> ''),
    checked_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    version TEXT NOT NULL,
    PRIMARY KEY (claim_id, evidence_id)
);

CREATE INDEX claim_evidence_evidence_id_idx ON claim_evidence (evidence_id);

-- Deterministic checks run before any verifier provider call.
CREATE TABLE evidence_checks (
    check_id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id TEXT NOT NULL REFERENCES claims (claim_id) ON DELETE CASCADE,
    evidence_id TEXT,
    check_name TEXT NOT NULL,
    ok INTEGER NOT NULL CHECK (ok IN (0, 1)),
    code TEXT NOT NULL,
    reason TEXT NOT NULL,
    checked_at TEXT NOT NULL
);

CREATE INDEX evidence_checks_claim_id_idx ON evidence_checks (claim_id);
CREATE INDEX evidence_checks_evidence_id_idx ON evidence_checks (evidence_id);
"""

