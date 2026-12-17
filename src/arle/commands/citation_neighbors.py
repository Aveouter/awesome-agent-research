"""citation-neighbors: read-only OpenAlex depth-1 citation edges."""
from __future__ import annotations

from ..envelope import CommandResult, success
from ..providers.openalex_citations import (
    DEFAULT_DIRECTION,
    DEFAULT_LIMIT,
    DEPTH,
    MAX_LIMIT,
    citation_neighbors,
)

NAME = "citation-neighbors"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="List direct OpenAlex citation neighbors as sourced cites edges.",
        description=(
            "Read depth-1 OpenAlex citation neighbors. forward reads the work's "
            "referenced_works (seed cites reference); backward reads "
            "/works?filter=cites:<seed> (citing work cites seed). Read-only: no "
            "database, catalog, note or Git file is written. A citation edge is "
            "not evidence that the citing work supports or contrasts a claim."
        ),
    )
    parser.add_argument(
        "--openalex-id",
        required=True,
        help="OpenAlex work id, e.g. W2741809807 (URL and openalex: alias forms are accepted).",
    )
    parser.add_argument(
        "--direction",
        default=DEFAULT_DIRECTION,
        help="forward, backward or both (default: both).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=(
            f"Maximum edges returned for the whole call "
            f"(default {DEFAULT_LIMIT}, max {MAX_LIMIT})."
        ),
    )
    parser.add_argument(
        "--depth",
        type=int,
        default=DEPTH,
        help="Fixed depth 1: only direct citation neighbors are supported.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    """Adapt CLI arguments to the provider; cli prints the envelope."""
    result = citation_neighbors(
        args.openalex_id,
        direction=getattr(args, "direction", DEFAULT_DIRECTION),
        limit=args.limit,
        depth=getattr(args, "depth", DEPTH),
    )
    return success(result.to_dict())
