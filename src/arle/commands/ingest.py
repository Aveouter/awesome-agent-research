"""ingest/get-passage/list-passages: local HTML/text ingest and retrieval."""
from __future__ import annotations

from ..db import use_database
from ..document_store import get_passage, ingest_parsed, list_passages, load_input
from ..envelope import CommandResult, success

NAME = "ingest"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Ingest an explicit local HTML or text file into traceable passages.",
    )
    parser.add_argument(
        "--work-id", required=True, metavar="ID", help="Existing local Work id."
    )
    parser.add_argument(
        "--input",
        required=True,
        metavar="PATH",
        help="Explicit local .html/.htm/.txt file (never downloaded).",
    )
    parser.add_argument(
        "--source-url",
        default=None,
        metavar="URL",
        help="Optional provenance URL recorded as metadata; never fetched.",
    )
    parser.add_argument(
        "--version-label",
        default=None,
        metavar="LABEL",
        help="Optional human-readable version label.",
    )
    parser.set_defaults(handler=handle_ingest)

    parser = subparsers.add_parser(
        "get-passage", help="Read one stored passage by its passage id."
    )
    parser.add_argument(
        "--passage-id", required=True, metavar="ID", help="Stored passage id."
    )
    parser.set_defaults(handler=handle_get_passage)

    parser = subparsers.add_parser(
        "list-passages",
        help="List passage metadata in ordinal order for a stored document version.",
    )
    parser.add_argument(
        "--version-id", required=True, metavar="ID", help="Stored document version id."
    )
    parser.set_defaults(handler=handle_list_passages)


def handle_ingest(args) -> CommandResult:
    # Validate and parse the explicit local file before touching the database.
    parsed = load_input(args.input)
    with use_database(args.db) as connection:
        outcome = ingest_parsed(
            connection,
            args.work_id,
            parsed,
            source_url=args.source_url,
            version_label=args.version_label,
        )
    return success(outcome.to_dict())


def handle_get_passage(args) -> CommandResult:
    with use_database(args.db) as connection:
        passage, version, digest = get_passage(connection, args.passage_id)
    return success(
        {
            "passage": passage.to_dict(),
            "content_sha256": digest,
            "version": version.to_dict(),
        }
    )


def handle_list_passages(args) -> CommandResult:
    with use_database(args.db) as connection:
        version, summaries = list_passages(connection, args.version_id)
    return success(
        {
            "version": version.to_dict(),
            "passage_count": len(summaries),
            "passages": [summary.to_dict() for summary in summaries],
        }
    )
