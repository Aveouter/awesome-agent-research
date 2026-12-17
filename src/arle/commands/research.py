"""research / get-research-run: the T18 evidence-package commands."""
from __future__ import annotations

from ..analysis.verify import build_verifier_provider
from ..db import use_database
from ..envelope import CommandResult, success
from ..providers.generation import build_provider
from ..research import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    DEFAULT_MAX_CALLS,
    DEFAULT_MAX_PAPERS,
    DEFAULT_MAX_SECONDS,
    DEFAULT_MAX_TOKENS,
    ResearchLimits,
    get_research_run,
)
from ..retrieval.bm25 import DEFAULT_K
from ..runs import start_research_job

NAME = "research"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Run a budgeted local research question into a versioned evidence package.",
        description=(
            "Run fixed local search, active-passage search, extraction, independent "
            "verification, comparison and citation rendering. The default providers "
            "are deterministic offline fakes. External OpenAlex discovery and "
            "citation lookup happen only with --external. The run and its artifacts "
            "are persisted in the explicit local SQLite database; Git and human "
            "reading state are never written."
        ),
    )
    parser.add_argument("--question", required=True, help="Non-empty research question.")
    parser.add_argument(
        "--idempotency-key",
        default=None,
        metavar="KEY",
        help=(
            "Reuse the same job for an identical request; a different request "
            "with the same key returns idempotency_conflict."
        ),
    )
    parser.add_argument(
        "--max-papers",
        type=int,
        default=DEFAULT_MAX_PAPERS,
        help=f"Maximum local candidate Works to process (default {DEFAULT_MAX_PAPERS}, max 100).",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=DEFAULT_MAX_CALLS,
        help=(
            "Run-wide extractor + verifier provider call budget "
            f"(default {DEFAULT_MAX_CALLS})."
        ),
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help=(
            "Run-wide conservative prompt+response token budget in UTF-8 bytes "
            f"(default {DEFAULT_MAX_TOKENS})."
        ),
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=DEFAULT_MAX_SECONDS,
        help=f"Run-wide wall-clock budget in seconds (default {DEFAULT_MAX_SECONDS}).",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=DEFAULT_K,
        help=f"Passages per Work and search round (default {DEFAULT_K}, range 1-100).",
    )
    parser.add_argument(
        "--call-timeout",
        type=float,
        default=DEFAULT_CALL_TIMEOUT_SECONDS,
        help=(
            "Per-provider-call timeout in seconds "
            f"(default {DEFAULT_CALL_TIMEOUT_SECONDS})."
        ),
    )
    parser.add_argument(
        "--provider",
        default="fake",
        help="Extraction provider name: fake (offline default) or openai-compatible.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Extraction model label/pass-through for the selected provider.",
    )
    parser.add_argument(
        "--verifier-provider",
        default="fake",
        help="Verification provider name (default: fake, the offline abstaining baseline).",
    )
    parser.add_argument(
        "--verifier-model",
        default=None,
        help="Verifier model label recorded with each evidence relation.",
    )
    parser.add_argument(
        "--external",
        action="store_true",
        help=(
            "Opt in to OpenAlex discovery and depth-1 citation lookup for local "
            "OpenAlex aliases. Without this flag no network call is made."
        ),
    )
    parser.set_defaults(handler=handle)

    for command_name in ("get-research-run",):
        get_parser = subparsers.add_parser(
            command_name,
            help="Read a persisted research run, its evidence package and artifacts.",
        )
        get_parser.add_argument(
            "--run-id", required=True, metavar="ID", help="run_id returned by research."
        )
        get_parser.set_defaults(handler=handle_get_research_run)


def handle(args) -> CommandResult:
    extraction_provider = build_provider(args.provider, model=args.model)
    verification_provider = build_verifier_provider(args.verifier_provider)
    limits = ResearchLimits(
        max_papers=args.max_papers,
        max_calls=args.max_calls,
        max_tokens=args.max_tokens,
        max_seconds=args.max_seconds,
        k=args.k,
        call_timeout_seconds=args.call_timeout,
    )
    with use_database(args.db) as connection:
        outcome = start_research_job(
            connection,
            args.question,
            limits=limits,
            extraction_provider=extraction_provider,
            verification_provider=verification_provider,
            extraction_model=args.model,
            verifier_model=args.verifier_model,
            external=bool(args.external),
            idempotency_key=getattr(args, "idempotency_key", None),
        )
    return success(outcome.package, warnings=list(outcome.warnings))


def handle_get_research_run(args) -> CommandResult:
    with use_database(args.db) as connection:
        data = get_research_run(connection, args.run_id)
    return success(data)
