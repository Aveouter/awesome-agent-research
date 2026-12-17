"""compare: read persisted claims into a comparable matrix and conditional synthesis."""
from __future__ import annotations

from ..analysis.compare import compare_claims
from ..db import use_database
from ..envelope import CommandResult, success

NAME = "compare"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Compare persisted claims under an explicit comparability gate, never averaging conflicts.",
        description=(
            "Read explicitly selected persisted claims from the local ARLE database, align "
            "them on dataset, split, metric, unit, budget, model, version, baseline and task, "
            "and return a JSON comparison matrix plus conditional synthesis and Markdown. "
            "The command is read-only: missing or unequal conditions are incomparable, percent "
            "and proportion are converted deterministically, conflicts keep their original "
            "values, and inference claims are labelled separately."
        ),
    )
    parser.add_argument(
        "--claims",
        required=True,
        action="append",
        nargs="+",
        metavar="CLAIM_ID",
        help=(
            "One or more persisted T15 claim ids (space separated, comma separated, or the "
            "option repeated). Output order is deterministic and independent of input order."
        ),
    )
    parser.add_argument(
        "--question",
        required=True,
        metavar="TEXT",
        help="Non-empty research question framing the report; it does not filter or retrieve claims.",
    )
    parser.set_defaults(handler=handle_compare)


def _flatten_claim_ids(raw: object) -> list[str]:
    claim_ids: list[str] = []
    for group in raw or []:
        if isinstance(group, str):
            group = [group]
        for value in group:
            for piece in str(value).split(","):
                text = piece.strip()
                if text and text not in claim_ids:
                    claim_ids.append(text)
    return claim_ids


def handle_compare(args) -> CommandResult:
    claim_ids = _flatten_claim_ids(args.claims)
    with use_database(args.db) as connection:
        data = compare_claims(connection, claim_ids, args.question)
    return success(data)
