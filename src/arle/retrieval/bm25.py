"""Paragraph-level BM25 retrieval over the active document versions (ARLE T12).

The SQLite FTS5 table and its triggers are created by migration
0011_passage_search.  User text is never spliced into an FTS5 expression:
every searchable alphanumeric run is quoted and joined with OR, and all values
cross the SQLite boundary as bound parameters.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from ..errors import ArleError

DEFAULT_K = 5
MAX_K = 100

_COUNT_SQL = """
SELECT COUNT(*)
FROM passage_fts
JOIN passages AS p ON p.rowid = passage_fts.rowid
JOIN document_versions AS dv ON dv.version_id = p.version_id
JOIN active_versions AS av ON av.version_id = p.version_id
WHERE passage_fts MATCH :match
  AND (:work_id IS NULL OR dv.work_id = :work_id)
  AND (:section IS NULL OR p.section = :section)
"""

_SEARCH_SQL = """
SELECT p.passage_id, p.version_id, dv.work_id, p.section, p.ordinal,
       p.locator, bm25(passage_fts) AS bm25_value
FROM passage_fts
JOIN passages AS p ON p.rowid = passage_fts.rowid
JOIN document_versions AS dv ON dv.version_id = p.version_id
JOIN active_versions AS av ON av.version_id = p.version_id
WHERE passage_fts MATCH :match
  AND (:work_id IS NULL OR dv.work_id = :work_id)
  AND (:section IS NULL OR p.section = :section)
ORDER BY bm25_value ASC, p.passage_id ASC
LIMIT :k
"""


@dataclass(frozen=True)
class PassageHit:
    """One ranked active-version passage, without its raw text."""

    work_id: str
    version_id: str
    passage_id: str
    section: str | None
    ordinal: int
    locator: dict[str, object]
    score: float

    def to_dict(self) -> dict[str, object]:
        return {
            "work_id": self.work_id,
            "version_id": self.version_id,
            "passage_id": self.passage_id,
            "section": self.section,
            "ordinal": self.ordinal,
            "locator": self.locator,
            "score": self.score,
        }


@dataclass(frozen=True)
class SearchOutcome:
    """The complete, versioned search response payload."""

    query: str
    k: int
    work_id: str | None
    section: str | None
    total: int
    hits: tuple[PassageHit, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "k": self.k,
            "work_id": self.work_id,
            "section": self.section,
            "total": self.total,
            "results": [hit.to_dict() for hit in self.hits],
        }


def query_terms(query: str) -> tuple[str, ...]:
    """Split a raw query into distinct unicode alphanumeric runs.

    FTS5 unicode61 treats punctuation and whitespace as separators, so these
    runs are the tokens a plain search would look for.  Duplicates are removed
    case-insensitively while the first spelling is kept.
    """
    terms: list[str] = []
    current: list[str] = []
    for character in query:
        if character.isalnum():
            current.append(character)
        elif current:
            terms.append("".join(current))
            current = []
    if current:
        terms.append("".join(current))
    unique: list[str] = []
    seen: set[str] = set()
    for term in terms:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(term)
    return tuple(unique)


def build_match_query(query: str) -> str:
    """Build an FTS5 expression made only of quoted literal query terms."""
    terms = query_terms(query)
    if not terms:
        raise ArleError(
            "invalid_query",
            "query must contain at least one alphanumeric search term",
        )
    return " OR ".join(
        '"' + term.replace('"', '""') + '"' for term in terms
    )


def _normalize_query(query: object) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ArleError("invalid_query", "query must be a non-empty string")
    return query.strip()


def _normalize_filter(value: object, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ArleError(
            "invalid_" + field,
            f"{field} filter must be a non-empty string or null",
        )
    value = value.strip()
    if not value:
        raise ArleError("invalid_" + field, f"{field} filter must not be blank")
    return value


def _validate_k(k: object) -> int:
    if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= MAX_K:
        raise ArleError(
            "invalid_k", f"k must be an integer between 1 and {MAX_K}"
        )
    return k


def search_passages(
    connection: sqlite3.Connection,
    query: str,
    k: int = DEFAULT_K,
    *,
    work_id: str | None = None,
    section: str | None = None,
) -> SearchOutcome:
    """Return up to k active-version passage hits ordered by BM25, then id.

    ``score`` is the negation of SQLite FTS5 ``bm25()``, so higher is better.
    Ties are broken by ascending passage_id.  ``total`` counts every matching
    active-version passage before the k limit is applied.
    """
    normalized_query = _normalize_query(query)
    match = build_match_query(normalized_query)
    normalized_k = _validate_k(k)
    normalized_work_id = _normalize_filter(work_id, "work_id")
    normalized_section = _normalize_filter(section, "section")
    parameters = {
        "match": match,
        "work_id": normalized_work_id,
        "section": normalized_section,
        "k": normalized_k,
    }
    total = int(connection.execute(_COUNT_SQL, parameters).fetchone()[0])
    rows = connection.execute(_SEARCH_SQL, parameters).fetchall()
    hits: list[PassageHit] = []
    for row in rows:
        score = -float(row[6])
        if score == 0.0:
            score = 0.0
        hits.append(
            PassageHit(
                work_id=row[2],
                version_id=row[1],
                passage_id=row[0],
                section=row[3],
                ordinal=row[4],
                locator=json.loads(row[5]),
                score=score,
            )
        )
    return SearchOutcome(
        query=normalized_query,
        k=normalized_k,
        work_id=normalized_work_id,
        section=normalized_section,
        total=total,
        hits=tuple(hits),
    )


__all__ = [
    "DEFAULT_K",
    "MAX_K",
    "PassageHit",
    "SearchOutcome",
    "build_match_query",
    "query_terms",
    "search_passages",
]
