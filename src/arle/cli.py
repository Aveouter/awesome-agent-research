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


def _write_stdout(payload: bytes) -> None:
    """Write one UTF-8 JSON object regardless of the locale stdout codec."""
    stream = sys.stdout
    buffer = getattr(stream, "buffer", None)
    if buffer is not None:
        stream.flush()
        buffer.write(payload)
        buffer.flush()
    else:
        stream.write(payload.decode("utf-8"))
        stream.flush()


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

    try:
        payload = (render(result) + "\n").encode("utf-8")
    except Exception as exc:  # e.g. a handler returned non-JSON-serializable data
        result = _failure_from_exception(exc)
        payload = (render(result, ensure_ascii=True) + "\n").encode("ascii")

    try:
        _write_stdout(payload)
    except Exception as exc:
        # A text-only stdout stream can still use a narrow legacy codec.  An
        # ASCII-only envelope is valid JSON under any ASCII-compatible codec.
        fallback = _failure_from_exception(exc)
        try:
            _write_stdout((render(fallback, ensure_ascii=True) + "\n").encode("ascii"))
        except Exception:
            return 1
        return 1
    return 0 if not result.errors else 1