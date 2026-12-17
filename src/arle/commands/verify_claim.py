"""verify-claim/get-claim/get-evidence: independent claim verification commands."""
from __future__ import annotations

from ..analysis.verify import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_SECONDS,
    VerificationLimits,
    build_verifier_provider,
    get_claim,
    get_evidence,
    load_verification_request,
    verify_claim,
)
from ..db import use_database
from ..envelope import CommandResult, success

NAME = "verify-claim"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Independently verify a claim against its cited local evidence.",
        description=(
            "Run deterministic evidence/locator/hash/unit checks, then ask an "
            "isolated verifier provider for per-evidence semantic relations and "
            "persist the claim, evidence snapshots and checks locally."
        ),
    )
    parser.add_argument(
        "--input",
        required=True,
        metavar="PATH",
        help="Explicit local verification request JSON file.",
    )
    parser.add_argument(
        "--provider",
        default="fake",
        help="Verifier provider name (default: fake, the offline abstaining baseline).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Verifier model label recorded with each evidence relation.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=f"Conservative prompt+response token budget (default {DEFAULT_MAX_TOKENS}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Seconds allowed for the verifier provider call (default {DEFAULT_TIMEOUT_SECONDS}).",
    )
    parser.set_defaults(handler=handle_verify_claim)

    parser = subparsers.add_parser(
        "get-claim",
        help="Read one persisted verification claim with its evidence relations and checks.",
    )
    parser.add_argument(
        "--claim-id", required=True, metavar="ID", help="Persisted claim id returned by verify-claim."
    )
    parser.set_defaults(handler=handle_get_claim)

    parser = subparsers.add_parser(
        "get-evidence",
        help="Read one stored evidence snapshot and the claim relations that cite it.",
    )
    parser.add_argument(
        "--evidence-id", required=True, metavar="ID", help="Stored evidence (passage) id."
    )
    parser.set_defaults(handler=handle_get_evidence)


def handle_verify_claim(args) -> CommandResult:
    request = load_verification_request(args.input)
    provider = build_verifier_provider(args.provider, model=args.model)
    limits = VerificationLimits(
        timeout_seconds=args.timeout,
        max_tokens=args.max_tokens,
    )
    with use_database(args.db) as connection:
        outcome = verify_claim(
            connection,
            request,
            provider=provider,
            model=args.model,
            limits=limits,
        )
    return success(outcome.data, warnings=list(outcome.warnings))


def handle_get_claim(args) -> CommandResult:
    with use_database(args.db) as connection:
        data = get_claim(connection, args.claim_id)
    return success(data)


def handle_get_evidence(args) -> CommandResult:
    with use_database(args.db) as connection:
        data = get_evidence(connection, args.evidence_id)
    return success(data)

