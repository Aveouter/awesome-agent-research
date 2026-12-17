"""Work identity and read queries for the local ARLE catalog."""
from __future__ import annotations

import sqlite3
import uuid
from collections import defaultdict

from .errors import ArleError
from .models import Work

WORK_ID_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/work",
)
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 1000


def canonical_alias(value: str) -> str:
    """Normalize an alias: trim, collapse whitespace, Unicode casefold."""
    return " ".join(value.split()).casefold()


def work_id_for_alias(alias: str) -> str:
    """Deterministic uuid5 of the first canonical alias."""
    canonical = canonical_alias(alias)
    if not canonical:
        raise ValueError("alias must not be empty")
    return str(uuid.uuid5(WORK_ID_NAMESPACE, canonical))


def search_works(
    connection: sqlite3.Connection,
    query: str,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> tuple[list[Work], int]:
    """Return matching Works ordered by (title.casefold(), work_id) and the total.

    T07 extends the T06-matched fields (title, work_id, aliases, repo_paper_id)
    with the imported citation citekey.  The Work JSON shape is unchanged.
    """
    if not isinstance(query, str) or not query.strip():
        raise ArleError("invalid_query", "query must be a non-empty string")
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_SEARCH_LIMIT
    ):
        raise ArleError(
            "invalid_limit",
            f"limit must be an integer between 1 and {MAX_SEARCH_LIMIT}",
        )
    needle = query.strip().casefold()
    aliases: dict[str, list[str]] = defaultdict(list)
    for row in connection.execute(
        "SELECT work_id, alias FROM work_aliases "
        "ORDER BY is_canonical DESC, alias ASC"
    ):
        aliases[row[0]].append(row[1])
    matches: list[Work] = []
    for row in connection.execute(
        "SELECT w.work_id, w.title, w.year, w.repo_paper_id, c.citekey "
        "FROM works w "
        "LEFT JOIN work_citations c ON c.work_id = w.work_id"
    ):
        work_id, title, year, repo_paper_id, citekey = (
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
        )
        work_aliases = aliases.get(work_id, [])
        haystacks = [
            title,
            work_id,
            repo_paper_id or "",
            citekey or "",
            *work_aliases,
        ]
        if any(needle in haystack.casefold() for haystack in haystacks):
            matches.append(
                Work(
                    work_id=work_id,
                    title=title,
                    year=year,
                    aliases=list(work_aliases),
                    repo_paper_id=repo_paper_id,
                )
            )
    matches.sort(key=lambda work: (work.title.casefold(), work.work_id))
    total = len(matches)
    return matches[:limit], total
