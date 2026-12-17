"""eval: run the offline ARLE benchmark runner and write a JSON report."""
from __future__ import annotations

from ..envelope import CommandResult, success
from ..errors import ArleError
from ..eval.runner import (
    get_system,
    load_dataset,
    resolve_report_path,
    run_benchmark,
    write_report,
)

NAME = "eval"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Run an offline benchmark fixture and write a JSON report outside the repository.",
    )
    parser.add_argument(
        "--dataset",
        required=True,
        metavar="PATH",
        help="Path to a local synthetic benchmark fixture in JSONL format.",
    )
    parser.add_argument(
        "--system",
        required=True,
        metavar="NAME",
        help="Benchmark system to run (built in: local, candidate-order).",
    )
    parser.add_argument(
        "--baseline",
        metavar="NAME",
        help="Optional baseline system (built in: candidate-order); adds a paired-bootstrap comparison.",
    )
    parser.add_argument(
        "--out",
        required=True,
        metavar="PATH",
        help="Report path; must be outside the Git work tree.",
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    out_path = resolve_report_path(args.out)
    dataset = load_dataset(args.dataset)
    candidate = get_system(args.system)
    systems: list[tuple[str, object]] = [(args.system, candidate)]
    if args.baseline is not None:
        if args.baseline == args.system:
            raise ArleError("invalid_option", "--baseline must differ from --system.")
        baseline = get_system(args.baseline)
        systems = [(args.baseline, baseline), (args.system, candidate)]
    report = run_benchmark(dataset, systems)
    write_report(out_path, report)
    return success({"out": str(out_path), "report": report})