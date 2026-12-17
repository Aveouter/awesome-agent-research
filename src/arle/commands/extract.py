"""extract: candidate claims and field evidence from active-version passages."""
from __future__ import annotations

from ..analysis.extract import (
    DEFAULT_MAX_CALLS,
    DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_SECONDS,
    ExtractionLimits,
    extract_claims,
)
from ..db import use_database
from ..envelope import CommandResult, success
from ..providers.generation import build_provider
from ..retrieval.bm25 import DEFAULT_K, MAX_K

NAME = "extract"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Extract unverified candidate claims with per-field passage evidence.",
        description=(
            "Read the top-k active-version passages for one Work and ask the "
            "selected provider for structured candidate claims. The default fake "
            "provider is deterministic and offline. Nothing is written to Git "
            "or the database; every claim stays assessment=unverified."
        ),
    )
    parser.add_argument("--question", required=True, help="Research question to extract for.")
    parser.add_argument("--work-id", required=True, metavar="ID", help="Existing local Work id.")
    parser.add_argument(
        "--k",
        type=int,
        default=DEFAULT_K,
        help=f"Number of BM25 passages to send (default {DEFAULT_K}, range 1-{MAX_K}).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=(
            "Conservative total token budget for prompt plus response "
            f"(default {DEFAULT_MAX_TOKENS}; counted as UTF-8 bytes)."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Seconds allowed for the provider call (default {DEFAULT_TIMEOUT_SECONDS}).",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=DEFAULT_MAX_CALLS,
        help=f"Maximum provider calls allowed (default {DEFAULT_MAX_CALLS}).",
    )
    parser.add_argument(
        "--provider",
        default="fake",
        help="Provider name: fake (offline default) or openai-compatible.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model name for a remote provider; overrides ARLE_OPENAI_MODEL.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    provider = build_provider(args.provider, model=args.model)
    limits = ExtractionLimits(
        k=args.k,
        max_tokens=args.max_tokens,
        timeout_seconds=args.timeout,
        max_calls=args.max_calls,
    )
    with use_database(args.db) as connection:
        outcome = extract_claims(
            connection,
            args.question,
            args.work_id,
            provider=provider,
            limits=limits,
        )
    return success(outcome.to_dict())
