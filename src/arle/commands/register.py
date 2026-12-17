"""register: generate and apply idempotent Register change proposals."""
from __future__ import annotations

from ..envelope import CommandResult, success
from ..errors import ArleError
from ..registration import PAPER_FAMILIES, run_registration

NAME = "register"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Generate (default dry-run) or apply an idempotent Register change proposal.",
        description=(
            "Read a candidate JSON file, dedupe it by repository aliases, allocate the "
            "next unused family ID and render the tracker, note, BibTeX, citekey map and "
            "inbox updates. Dry-run is the default and never writes the repository. "
            "--apply requires the content revision printed by dry-run."
        ),
    )
    parser.add_argument("--repo", required=True, metavar="PATH", help="Research repository checkout.")
    parser.add_argument("--candidate", required=True, metavar="PATH", help="Candidate JSON file.")
    parser.add_argument("--family", required=True, choices=PAPER_FAMILIES, help="Paper ID family.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Emit a validated patch only (default).")
    mode.add_argument("--apply", action="store_true", help="Publish the proposal inside --repo.")
    parser.add_argument(
        "--expected-revision",
        default=None,
        metavar="SHA256",
        help="Required with --apply: the revision returned by the dry-run proposal.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    applying = bool(getattr(args, "apply", False))
    expected = getattr(args, "expected_revision", None)
    if applying and not expected:
        raise ArleError(
            "usage_error", "--apply requires --expected-revision from a dry-run proposal"
        )
    if not applying and expected:
        raise ArleError(
            "usage_error", "--expected-revision is only valid together with --apply"
        )
    data = run_registration(
        args.repo,
        args.candidate,
        args.family,
        apply=applying,
        expected_revision=expected,
    )
    return success(data)
