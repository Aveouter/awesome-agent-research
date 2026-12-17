"""Argument parsing, command discovery and envelope emission."""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence

from . import commands
from .envelope import CommandResult, render
from .errors import ArleError


class ArleArgumentParser(argparse.ArgumentParser):
    """Turn argparse failures into envelope errors instead of plain text."""

    def error(self, message: str) -> None:
        raise ArleError("usage_error", message)


def build_parser(command_package: str | None = None) -> argparse.ArgumentParser:
    """Build the parser from discovered command modules (no central command edits)."""
    parser = ArleArgumentParser(
        prog="arle",
        description="Agent Research Literature Engine local catalog CLI.",
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        help="SQLite database path; overrides the ARLE_DB environment variable.",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    for module in commands.iter_command_modules(command_package):
        register = getattr(module, "register", None)
        if not callable(register):
            raise ArleError(
                "command_registration_error",
                f"Command module {module.__name__} must define register(subparsers)",
            )
        register(subparsers)
    return parser


def _failure_from_exception(exc: Exception) -> CommandResult:
    if isinstance(exc, ArleError):
        return CommandResult(errors=[{"code": exc.code, "message": exc.message}])
    if isinstance(exc, sqlite3.Error):
        return CommandResult(errors=[{"code": "database_error", "message": str(exc)}])
    return CommandResult(
        errors=[{"code": "internal_error", "message": f"{type(exc).__name__}: {exc}"}]
    )


def main(argv: Sequence[str] | None = None) -> int:
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        handler = getattr(args, "handler", None)
        if handler is None:
            raise ArleError(
                "usage_error", "No command selected. Use --help to list commands."
            )
        result = handler(args)
        if not isinstance(result, CommandResult):
            raise TypeError("command handler must return arle.envelope.CommandResult")
    except Exception as exc:  # noqa: BLE001 - every failure must become an envelope
        result = _failure_from_exception(exc)
    sys.stdout.write(render(result) + "\n")
    return 0 if not result.errors else 1
