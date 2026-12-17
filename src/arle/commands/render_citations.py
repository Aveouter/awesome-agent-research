"""render-citations: export stable BibTeX / CSL-JSON citations for works."""
from __future__ import annotations

from ..citations import STYLES, render_citations
from ..db import use_database
from ..envelope import CommandResult, success

NAME = "render-citations"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Render persistent citekeys and citation entries for local works (read-only).",
    )
    parser.add_argument(
        "--work-id",
        dest="work_ids",
        action="append",
        required=True,
        metavar="ID",
        help="A Work id or alias; repeat the option to render several works.",
    )
    parser.add_argument(
        "--style",
        required=True,
        choices=STYLES,
        help="Citation output style: bibtex or csl-json.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    with use_database(args.db) as connection:
        exported = render_citations(connection, args.work_ids, args.style)
    return success(exported.data, warnings=exported.warnings)
