"""search-papers: deterministic local Work lookup by title or identifier."""
from __future__ import annotations

from ..catalog import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT, search_works
from ..db import use_database
from ..envelope import CommandResult, success

NAME = "search-papers"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Search the local Work catalog by title, alias, work ID or repo paper ID.",
    )
    parser.add_argument(
        "--query",
        required=True,
        help="Case-insensitive substring matched against title and identifiers.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_SEARCH_LIMIT,
        help=f"Maximum Works to return (default {DEFAULT_SEARCH_LIMIT}, max {MAX_SEARCH_LIMIT}).",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    with use_database(args.db) as connection:
        works, total = search_works(connection, args.query, args.limit)
    return success(
        {
            "query": args.query.strip(),
            "limit": args.limit,
            "total": total,
            "works": [work.to_dict() for work in works],
        }
    )
