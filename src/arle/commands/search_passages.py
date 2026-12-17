"""search-passages: paragraph-level BM25 over active document versions."""
from __future__ import annotations

from ..db import use_database
from ..envelope import CommandResult, success
from ..retrieval.bm25 import DEFAULT_K, MAX_K, search_passages

NAME = "search-passages"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Search active-version passages with SQLite FTS5 BM25.",
    )
    parser.add_argument(
        "--query",
        required=True,
        help="Words to search for; punctuation is treated as a separator.",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=DEFAULT_K,
        help=f"Maximum passages to return (default {DEFAULT_K}, range 1-{MAX_K}).",
    )
    parser.add_argument(
        "--work-id",
        default=None,
        metavar="ID",
        help="Optional exact Work id filter.",
    )
    parser.add_argument(
        "--section",
        default=None,
        metavar="SECTION",
        help="Optional exact section label filter.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    with use_database(args.db) as connection:
        outcome = search_passages(
            connection,
            args.query,
            k=args.k,
            work_id=args.work_id,
            section=args.section,
        )
    return success(outcome.to_dict())
