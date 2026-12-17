"""T12: paragraph-level BM25 retrieval over active document versions.

Ledger mapping: the ticket text calls this "migration 012", but migrations on
main use four-digit prefixes and already occupy 0001_initial and 0010_passages,
so the next free prefix is 0011.
"""

VERSION = "0011"
NAME = "0011_passage_search"
SQL = """-- T12: paragraph-level BM25 retrieval over active document versions.
-- Ticket "migration 012" maps to the next free four-digit ledger prefix,
-- 0011, because main already has 0001_initial and 0010_passages.

-- One active document version per Work.  T12 defines "active" as the most
-- recently inserted document version for that Work (the largest
-- document_versions rowid); re-ingesting an existing version does not change it.
CREATE TABLE active_versions (
    work_id TEXT PRIMARY KEY REFERENCES works (work_id) ON DELETE CASCADE,
    version_id TEXT NOT NULL UNIQUE REFERENCES document_versions (version_id)
        ON DELETE CASCADE,
    activated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Backfill databases that already hold T10 versions.  For each Work, the
-- last inserted version (largest rowid) is the active one.
INSERT INTO active_versions (work_id, version_id)
SELECT dv.work_id, dv.version_id
FROM document_versions AS dv
WHERE dv.rowid = (
    SELECT MAX(newer.rowid) FROM document_versions AS newer
    WHERE newer.work_id = dv.work_id
);

-- A newly inserted version becomes the active version of its Work.
CREATE TRIGGER document_versions_activate_insert
AFTER INSERT ON document_versions
BEGIN
    INSERT INTO active_versions (work_id, version_id)
    VALUES (NEW.work_id, NEW.version_id)
    ON CONFLICT (work_id) DO UPDATE SET
        version_id = excluded.version_id,
        activated_at = CURRENT_TIMESTAMP;
END;

-- FTS5 unicode61 index over every passage text.  The index is external
-- content keyed by passages.rowid, so no passage text is duplicated and the
-- passage id is joined back from the passages table.  Active-version filtering
-- happens at query time through active_versions.
CREATE VIRTUAL TABLE passage_fts USING fts5(
    text,
    content = 'passages',
    content_rowid = 'rowid',
    tokenize = 'unicode61'
);

INSERT INTO passage_fts (rowid, text)
SELECT p.rowid, p.text FROM passages AS p;

CREATE TRIGGER passages_fts_after_insert AFTER INSERT ON passages
BEGIN
    INSERT INTO passage_fts (rowid, text) VALUES (NEW.rowid, NEW.text);
END;

CREATE TRIGGER passages_fts_after_delete AFTER DELETE ON passages
BEGIN
    INSERT INTO passage_fts (passage_fts, rowid, text)
    VALUES ('delete', OLD.rowid, OLD.text);
END;

CREATE TRIGGER passages_fts_after_update AFTER UPDATE ON passages
BEGIN
    INSERT INTO passage_fts (passage_fts, rowid, text)
    VALUES ('delete', OLD.rowid, OLD.text);
    INSERT INTO passage_fts (rowid, text) VALUES (NEW.rowid, NEW.text);
END;
"""
