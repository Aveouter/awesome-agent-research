"""import-repo: read-only import of repository papers and citekey mappings."""
from __future__ import annotations

from ..db import use_database
from ..envelope import CommandResult, success
from ..repo_import import import_repository, load_repo_records, validate_repo

NAME = "import-repo"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Import existing papers and citekey mappings from a repository checkout (read-only).",
    )
    parser.add_argument(
        "--repo",
        required=True,
        metavar="PATH",
        help="Path to a research repository checkout; every input file is read only.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    # Validate the repository, then parse every source, before opening the DB.
    repo = validate_repo(args.repo)
    records = load_repo_records(repo)
    with use_database(args.db) as connection:
        report = import_repository(connection, records)
    if report.conflicts:
        errors = [
            {"code": "import_conflict", "message": message}
            for message in report.conflict_details
        ]
        return CommandResult(data=report.to_dict(), errors=errors)
    return success(report.to_dict())
