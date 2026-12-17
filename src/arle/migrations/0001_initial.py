"""T06: canonical local Works and aliases."""

VERSION = "0001"
NAME = "0001_initial"
SQL = """-- T06: canonical local Works and aliases.
CREATE TABLE works (
    work_id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK (trim(title) <> ''),
    year INTEGER CHECK (year IS NULL OR (year BETWEEN 1000 AND 2999)),
    repo_paper_id TEXT
);

CREATE UNIQUE INDEX works_repo_paper_id_unique
    ON works (repo_paper_id)
    WHERE repo_paper_id IS NOT NULL;

CREATE TABLE work_aliases (
    alias TEXT PRIMARY KEY CHECK (trim(alias) <> ''),
    work_id TEXT NOT NULL REFERENCES works (work_id) ON DELETE CASCADE,
    is_canonical INTEGER NOT NULL DEFAULT 0 CHECK (is_canonical IN (0, 1))
);

CREATE INDEX work_aliases_work_id_idx ON work_aliases (work_id);

CREATE UNIQUE INDEX work_aliases_one_canonical_idx
    ON work_aliases (work_id)
    WHERE is_canonical = 1;
"""
