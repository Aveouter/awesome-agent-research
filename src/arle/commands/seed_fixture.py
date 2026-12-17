"""seed-fixture: load a local synthetic JSON fixture into the Work catalog."""
from __future__ import annotations

from ..db import use_database
from ..envelope import CommandResult, success
from ..seed import load_fixture, seed_fixture

NAME = "seed-fixture"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Idempotently seed synthetic Works from a local JSON fixture.",
    )
    parser.add_argument(
        "--fixture",
        required=True,
        metavar="PATH",
        help="Path to a local synthetic JSON fixture (never downloaded).",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    payload = load_fixture(args.fixture)
    with use_database(args.db) as connection:
        report = seed_fixture(connection, payload)
    return success(report.to_dict())
