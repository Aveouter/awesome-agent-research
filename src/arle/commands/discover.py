"""discover: read-only OpenAlex candidate discovery with auditable metadata."""
from __future__ import annotations

from ..envelope import CommandResult, success
from ..providers.openalex import DEFAULT_LIMIT, MAX_LIMIT, discover_works

NAME = "discover"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Discover candidate works via OpenAlex without registering them.",
        description=(
            "Query the OpenAlex /works endpoint read-only. Each candidate carries "
            "query/provider provenance. Nothing is written to the catalog, database "
            "or Git repository, and full text is never downloaded."
        ),
    )
    parser.add_argument(
        "--query",
        required=True,
        help="Search text sent to the OpenAlex /works endpoint.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=(
            f"Maximum candidates to request via per_page "
            f"(default {DEFAULT_LIMIT}, max {MAX_LIMIT})."
        ),
    )
    parser.add_argument(
        "--filter",
        default=None,
        help="Optional OpenAlex filter expression, e.g. publication_year:ge:2020,is_oa:true.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    """Adapt CLI arguments to the provider; the envelope is printed only by cli."""
    result = discover_works(
        args.query,
        limit=args.limit,
        filter=getattr(args, "filter", None),
    )
    return success(result.to_dict())
