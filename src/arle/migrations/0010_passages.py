"""T10: local document versions and traceable passages."""

VERSION = "0010"
NAME = "0010_passages"
SQL = """-- T10: local document versions and traceable passages.
CREATE TABLE document_versions (
    version_id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL REFERENCES works (work_id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (trim(kind) <> ''),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    source_url TEXT,
    version_label TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX document_versions_work_id_idx ON document_versions (work_id);

CREATE TABLE passages (
    passage_id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL REFERENCES document_versions (version_id) ON DELETE CASCADE,
    section TEXT,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
    text TEXT NOT NULL CHECK (trim(text) <> ''),
    locator TEXT NOT NULL,
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),
    UNIQUE (version_id, ordinal)
);

CREATE INDEX passages_version_id_idx ON passages (version_id);
"""
