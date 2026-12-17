"""The versioned ARLE JSON response envelope shared by every command."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

SCHEMA_VERSION = "1.0"
Diagnostic = dict[str, str]


@dataclass
class CommandResult:
    """What a command handler returns; the CLI prints it as one JSON envelope."""

    data: object = None
    warnings: list[Diagnostic] = field(default_factory=list)
    errors: list[Diagnostic] = field(default_factory=list)


def success(data: object = None, warnings: list[Diagnostic] | None = None) -> CommandResult:
    return CommandResult(data=data, warnings=list(warnings or []), errors=[])


def failure(code: str, message: str) -> CommandResult:
    return CommandResult(data=None, errors=[{"code": code, "message": message}])


def as_envelope(result: CommandResult) -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "data": result.data,
        "warnings": result.warnings,
        "errors": result.errors,
    }


def render(result: CommandResult, *, ensure_ascii: bool = False) -> str:
    return json.dumps(as_envelope(result), ensure_ascii=ensure_ascii, separators=(",", ":"))