"""T07: citekey and original BibTeX entry imported for a Work."""

VERSION = "0020"
NAME = "0020_repo_import"
SQL = """-- T07: repository citation association (citekey + original BibTeX entry).
CREATE TABLE work_citations (
    work_id TEXT PRIMARY KEY REFERENCES works (work_id) ON DELETE CASCADE,
    citekey TEXT NOT NULL UNIQUE CHECK (trim(citekey) <> ''),
    bibtex TEXT NOT NULL CHECK (trim(bibtex) <> '')
);
"""
