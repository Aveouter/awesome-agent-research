"""get-run / resume / cancel: control persisted T22 research jobs."""
from __future__ import annotations

from ..db import use_database
from ..envelope import CommandResult, success
from ..runs import (
    cancel_research_job,
    get_research_job,
    resume_research_job,
)

NAME = "run_control"


def register(subparsers) -> None:
    get_parser = subparsers.add_parser(
        "get-run",
        help="Inspect a persisted research job: state, stages, budgets, package.",
        description=(
            "Read a T22 research job by run_id. The response shows the job "
            "state, stop_reason, lease, checkpoint stages with input/output "
            "hashes and actual budgets, and the persisted evidence package when "
            "the job has one. T18 research runs without a job row are shown as "
            "legacy completed runs."
        ),
    )
    get_parser.add_argument(
        "--run-id", required=True, metavar="ID", help="run_id returned by research."
    )
    get_parser.set_defaults(handler=handle_get_run)

    resume_parser = subparsers.add_parser(
        "resume",
        help="Continue an interrupted research job from its recorded stage boundaries.",
        description=(
            "Resume the same run_id. Completed extract/verify stages are replayed "
            "from their recorded outputs instead of calling the provider again; "
            "only missing provider stages are executed. Completed and cancelled "
            "runs are returned unchanged. A live lease from another worker gives "
            "run_lease_held."
        ),
    )
    resume_parser.add_argument(
        "--run-id", required=True, metavar="ID", help="run_id to resume."
    )
    resume_parser.set_defaults(handler=handle_resume)

    cancel_parser = subparsers.add_parser(
        "cancel",
        help="Cooperatively cancel a research job and return its partial evidence package.",
        description=(
            "Cancel a research job without starting a new provider stage. A live "
            "worker only receives a cancel request at its next safe checkpoint. "
            "An idle interrupted job is replayed from recorded stages and returned "
            "as a cancelled partial evidence package. Repeating cancel is a no-op."
        ),
    )
    cancel_parser.add_argument(
        "--run-id", required=True, metavar="ID", help="run_id to cancel."
    )
    cancel_parser.set_defaults(handler=handle_cancel)


def handle_get_run(args) -> CommandResult:
    with use_database(args.db) as connection:
        data = get_research_job(connection, args.run_id)
    return success(data)


def handle_resume(args) -> CommandResult:
    with use_database(args.db) as connection:
        outcome = resume_research_job(connection, args.run_id)
    return success(outcome.package, warnings=list(outcome.warnings))


def handle_cancel(args) -> CommandResult:
    with use_database(args.db) as connection:
        outcome = cancel_research_job(connection, args.run_id)
    return success(outcome.job)
