"""Standard MCP server contract for the ARLE Literature engine (T20).

The module is import-safe without the optional official MCP SDK: schema
definitions, argument validation and ``call_tool`` use only the standard
library.  ``create_server`` and ``run_stdio`` import the SDK lazily and raise
a structured ``mcp_dependency_missing`` error when the ``[mcp]`` extra is not
installed.

Every tool result is the shared T06 JSON envelope
``{schema_version, data, warnings, errors}``; failures keep the same shape and
set the MCP ``isError`` flag.  Tools never accept filesystem paths or command
lines and never write Git files: the SQLite database is selected only by the
server launcher (``--db`` or ``ARLE_DB``) through the T06 database helper.
"""
from __future__ import annotations

import importlib
import json
import math
import re
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from .. import __version__
from ..analysis.extract import (
    CLAIM_KINDS,
    DEFAULT_MAX_CALLS as EXTRACT_DEFAULT_MAX_CALLS,
    DEFAULT_MAX_TOKENS as EXTRACT_DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_SECONDS as EXTRACT_DEFAULT_TIMEOUT_SECONDS,
    FIELD_STATUSES,
    SCOPE_FIELDS,
)
from ..analysis.verify import (
    ACCESS_STATUSES,
    DEFAULT_MAX_TOKENS as VERIFY_DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_SECONDS as VERIFY_DEFAULT_TIMEOUT_SECONDS,
)
from ..catalog import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT
from ..citations import STYLES
from ..envelope import SCHEMA_VERSION, as_envelope, failure, success
from ..errors import ArleError
from ..providers.openalex_citations import (
    DEFAULT_DIRECTION,
    DEFAULT_LIMIT as NEIGHBOR_DEFAULT_LIMIT,
    DEPTH as NEIGHBOR_DEPTH,
    MAX_LIMIT as NEIGHBOR_MAX_LIMIT,
)
from ..research import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    DEFAULT_MAX_CALLS as RESEARCH_DEFAULT_MAX_CALLS,
    DEFAULT_MAX_PAPERS,
    DEFAULT_MAX_SECONDS,
    DEFAULT_MAX_TOKENS as RESEARCH_DEFAULT_MAX_TOKENS,
)
from ..retrieval.bm25 import DEFAULT_K, MAX_K

SERVER_NAME = "arle-literature"
TOOL_SCHEMA_VERSION = SCHEMA_VERSION

MISSING_MCP_MESSAGE = (
    "The ARLE MCP server requires the optional MCP SDK (the \"mcp\" extra). "
    "Install it with: python -m pip install -e \".[mcp]\""
)


@dataclass(frozen=True)
class ToolDefinition:
    """One MCP tool: its published input schema and read-only hint."""

    name: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool = True
    idempotent: bool = True

    @property
    def title(self) -> str:
        return self.name.replace("_", " ").title()

    def annotations(self) -> dict[str, object]:
        return {
            "title": self.title,
            "readOnlyHint": self.read_only,
            "destructiveHint": False,
            "idempotentHint": self.idempotent,
        }

    def to_mcp_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "outputSchema": ENVELOPE_OUTPUT_SCHEMA,
            "annotations": self.annotations(),
        }


# The shared envelope every tool returns in structuredContent.  ``data`` is
# deliberately unconstrained: each tool publishes the T06 data shape in its
# description and the ARLE docs.  Output schemas are advisory for clients and
# are not run through the SDK validator (the handler returns CallToolResult).
ENVELOPE_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "string", "const": SCHEMA_VERSION},
        "data": {},
        "warnings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["code", "message"],
                "additionalProperties": False,
            },
        },
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["code", "message"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["schema_version", "data", "warnings", "errors"],
    "additionalProperties": False,
}


def _object_schema(
    properties: dict[str, dict[str, Any]], required: Sequence[str] = ()
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def _string(description: str, *, min_length: int = 1, max_length: int | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string", "minLength": min_length, "description": description}
    if max_length is not None:
        schema["maxLength"] = max_length
    return schema


def _optional_string(description: str) -> dict[str, Any]:
    return {"type": ["string", "null"], "default": None, "description": description}


def _optional_scalar(description: str) -> dict[str, Any]:
    return {
        "type": ["string", "number", "boolean", "null"],
        "description": description,
    }


def _verify_request_schema() -> dict[str, Any]:
    """JSON Schema for the T15 verification-request object (never a file path)."""
    scope = _object_schema(
        {name: {"type": ["string", "null"], "maxLength": 1000} for name in SCOPE_FIELDS},
        required=SCOPE_FIELDS,
    )
    field = _object_schema(
        {
            "name": {"type": "string", "minLength": 1, "maxLength": 200},
            "value": _optional_scalar(
                "JSON scalar reported for this field; null only for not_reported."
            ),
            "evidence_ids": {
                "type": "array",
                "items": {"type": "string", "minLength": 1, "maxLength": 200},
                "description": "Field evidence ids; must be a subset of claim.evidence_ids.",
            },
            "status": {"type": "string", "enum": list(FIELD_STATUSES)},
        },
        required=("name", "value", "evidence_ids", "status"),
    )
    claim = _object_schema(
        {
            "claim_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "kind": {"type": "string", "enum": list(CLAIM_KINDS)},
            "proposition": {"type": "string", "minLength": 1, "maxLength": 4000},
            "scope": scope,
            "fields": {"type": "array", "items": field},
            "evidence_ids": {
                "type": "array",
                "items": {"type": "string", "minLength": 1, "maxLength": 200},
                "description": "May be empty: an unreferenced claim verifies as unverified.",
            },
            "assessment": {
                "type": "string",
                "description": "Ignored by verification; the verifier derives the assessment.",
            },
        },
        required=("claim_id", "kind", "proposition", "scope", "fields", "evidence_ids", "assessment"),
    )
    evidence = _object_schema(
        {
            "evidence_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "work_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "version_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "locator": {"type": "object", "description": "Locator JSON copied verbatim from the stored passage."},
            "content_sha256": {
                "type": "string",
                "pattern": "^[0-9a-f]{64}$",
                "description": "Lowercase 64-character hex digest of the passage text.",
            },
            "access_status": {"type": "string", "enum": list(ACCESS_STATUSES)},
        },
        required=("evidence_id", "work_id", "version_id", "locator", "content_sha256", "access_status"),
    )
    return _object_schema(
        {
            "schema_version": {"type": "string", "const": "1.0"},
            "work_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "claim": claim,
            "evidence": {"type": "array", "items": evidence},
        },
        required=("schema_version", "work_id", "claim", "evidence"),
    )


def _build_tool_definitions() -> tuple[ToolDefinition, ...]:
    verify_request = _verify_request_schema()
    provider_choices = ["fake", "openai-compatible"]
    definitions = [
        ToolDefinition(
            name="search_papers",
            description=(
                "Search the local ARLE Work catalog by case-insensitive substring over "
                "title, work_id, aliases, repo_paper_id and imported citekey. Read-only. "
                "Returns the T06 envelope with data {query, limit, total, works}. "
                "Structured errors: invalid_arguments, invalid_query, invalid_limit, "
                "database_not_configured, database_in_git_repo, database_error, migration_error."
            ),
            input_schema=_object_schema(
                {
                    "query": _string("Non-empty substring to match (trimmed; Unicode casefold)."),
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SEARCH_LIMIT,
                        "default": DEFAULT_SEARCH_LIMIT,
                        "description": "Maximum Works returned (1-1000; default 20).",
                    },
                },
                required=("query",),
            ),
        ),
        ToolDefinition(
            name="search_passages",
            description=(
                "Search active-version passages with SQLite FTS5 BM25. Read-only: returns "
                "the T06 envelope with data {query, k, work_id, section, total, results}; "
                "hits contain ids, locator and score but no passage text. Structured errors: "
                "invalid_arguments, invalid_query, invalid_k, invalid_work_id, invalid_section, "
                "database_not_configured, database_in_git_repo, database_error, migration_error."
            ),
            input_schema=_object_schema(
                {
                    "query": _string("Words to search for; punctuation is a separator."),
                    "k": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_K,
                        "default": DEFAULT_K,
                        "description": "Maximum passages returned (1-100; default 5).",
                    },
                    "work_id": _optional_string("Optional exact Work id filter."),
                    "section": _optional_string("Optional exact section label filter (case-sensitive)."),
                },
                required=("query",),
            ),
        ),
        ToolDefinition(
            name="get_evidence",
            description=(
                "Read one stored T15 evidence snapshot and the claim relations and checks "
                "that cite it. Read-only. Returns the T06 envelope. Structured errors: "
                "invalid_arguments, evidence_not_found, database_not_configured, "
                "database_in_git_repo, database_error, migration_error."
            ),
            input_schema=_object_schema(
                {
                    "evidence_id": _string("Stored evidence id (the passage id) returned by verify_claim."),
                },
                required=("evidence_id",),
            ),
        ),
        ToolDefinition(
            name="citation_neighbors",
            description=(
                "Read depth-1 OpenAlex citation neighbors (forward, backward or both). "
                "This tool may call the OpenAlex HTTP API; a citation edge is not evidence "
                "of support. No database is used. Returns the T06 envelope. Structured errors: "
                "invalid_arguments, invalid_openalex_id, invalid_direction, invalid_limit, "
                "invalid_depth, openalex_timeout, openalex_http_error, openalex_unreachable, "
                "openalex_invalid_json, openalex_invalid_response."
            ),
            input_schema=_object_schema(
                {
                    "openalex_id": _string("OpenAlex Work id (W123, openalex:W123 or an openalex.org URL)."),
                    "direction": {
                        "type": "string",
                        "enum": ["forward", "backward", "both"],
                        "default": DEFAULT_DIRECTION,
                        "description": "forward, backward or both (default both).",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": NEIGHBOR_MAX_LIMIT,
                        "default": NEIGHBOR_DEFAULT_LIMIT,
                        "description": "Maximum edges for the whole call (1-1000; default 10).",
                    },
                    "depth": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 1,
                        "default": NEIGHBOR_DEPTH,
                        "description": "Fixed depth 1: direct citation neighbors only.",
                    },
                },
                required=("openalex_id",),
            ),
            read_only=True,
            idempotent=True,
        ),
        ToolDefinition(
            name="extract",
            description=(
                "Extract unverified candidate claims with per-field passage evidence from "
                "one Work. The default fake provider is deterministic and offline; "
                "provider=openai-compatible is an explicit network opt-in and reads ARLE_OPENAI_* "
                "environment values. Does not write the database or repository. Returns the T06 "
                "envelope. Structured errors: invalid_arguments, invalid_question, invalid_work_id, "
                "work_not_found, no_passages, invalid_k, invalid_max_tokens, invalid_timeout, "
                "invalid_max_calls, invalid_provider, provider_not_configured, budget_exhausted, "
                "provider_timeout, provider_error; database errors as in T06."
            ),
            input_schema=_object_schema(
                {
                    "question": _string("Non-empty research question to extract against."),
                    "work_id": _string("Existing local Work id."),
                    "k": {"type": "integer", "minimum": 1, "maximum": MAX_K, "default": DEFAULT_K, "description": "Passages sent to the provider (1-100; default 5)."},
                    "max_tokens": {"type": "integer", "minimum": 1, "default": EXTRACT_DEFAULT_MAX_TOKENS, "description": "Prompt+response token budget in UTF-8 bytes (default 16384)."},
                    "timeout": {"type": "number", "exclusiveMinimum": 0, "default": EXTRACT_DEFAULT_TIMEOUT_SECONDS, "description": "Seconds allowed for the provider call (positive; default 30)."},
                    "max_calls": {"type": "integer", "minimum": 0, "default": EXTRACT_DEFAULT_MAX_CALLS, "description": "Maximum provider calls (>=0; default 1)."},
                    "provider": {"type": "string", "enum": provider_choices, "default": "fake", "description": "fake (offline default) or openai-compatible (explicit network)."},
                    "model": _optional_string("Model name for openai-compatible; overrides ARLE_OPENAI_MODEL."),
                },
                required=("question", "work_id"),
            ),
        ),
        ToolDefinition(
            name="verify_claim",
            description=(
                "Independently verify one T15 verification-request object against stored "
                "passages and persist the claim, evidence snapshots and checks in the local "
                "ARLE database. The request is a JSON object, never a filesystem path. The "
                "fake verifier is the offline abstaining default. Returns the T06 envelope. "
                "Structured errors: invalid_arguments, invalid_verification_request, "
                "work_not_found, invalid_timeout, invalid_max_tokens, invalid_provider; "
                "database errors as in T06."
            ),
            input_schema=_object_schema(
                {
                    "request": verify_request,
                    "provider": {"type": "string", "enum": ["fake"], "default": "fake", "description": "Only the offline abstaining fake verifier is available."},
                    "model": _optional_string("Model label recorded with each evidence relation."),
                    "max_tokens": {"type": "integer", "minimum": 1, "default": VERIFY_DEFAULT_MAX_TOKENS, "description": "Prompt+response token budget (default 16384)."},
                    "timeout": {"type": "number", "exclusiveMinimum": 0, "default": VERIFY_DEFAULT_TIMEOUT_SECONDS, "description": "Seconds allowed for the verifier call (positive; default 30)."},
                },
                required=("request",),
            ),
            read_only=False,
            idempotent=True,
        ),
        ToolDefinition(
            name="compare",
            description=(
                "Compare explicitly selected persisted claim ids under the T16 comparability "
                "gate and return the comparison matrix, conditional synthesis and Markdown. "
                "Read-only; never averages conflicts. Returns the T06 envelope. Structured "
                "errors: invalid_arguments, invalid_claims, invalid_question, claim_not_found, "
                "database_not_configured, database_in_git_repo, database_error, migration_error."
            ),
            input_schema=_object_schema(
                {
                    "claim_ids": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 200}, "minItems": 1, "description": "Persisted T15 claim ids to compare (at least one)."},
                    "question": _string("Non-empty research question framing the report."),
                },
                required=("claim_ids", "question"),
            ),
        ),
        ToolDefinition(
            name="render_citations",
            description=(
                "Render stable citekeys and BibTeX or CSL-JSON citations for local Works. "
                "Read-only; never edits references/library.bib. Returns the T06 envelope "
                "(data includes the full T17 export plus warnings). Structured errors: "
                "invalid_arguments, invalid_style, work_not_found, database_not_configured, "
                "database_in_git_repo, database_error, migration_error, invalid_citation."
            ),
            input_schema=_object_schema(
                {
                    "work_ids": {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1, "description": "Work ids or existing canonical aliases to render (at least one)."},
                    "style": {"type": "string", "enum": list(STYLES), "description": "Citation output style: bibtex or csl-json."},
                },
                required=("work_ids", "style"),
            ),
        ),
        ToolDefinition(
            name="research",
            description=(
                "Run the fixed budgeted research pipeline (local search, passage search, "
                "extract, verify, compare, citations) and persist a versioned evidence package "
                "run plus artifacts in the local ARLE database. The default fake providers are "
                "offline; external=false avoids all OpenAlex network calls. Budget exhaustion "
                "is structured in data.execution.stop_reason (budget_exhausted), not an "
                "envelope error. Structured errors: invalid_arguments, invalid_question, "
                "invalid_max_papers, invalid_max_calls, invalid_max_tokens, invalid_max_seconds, "
                "invalid_k, invalid_timeout, invalid_provider, provider_not_configured; "
                "database errors as in T06."
            ),
            input_schema=_object_schema(
                {
                    "question": _string("Non-empty research question."),
                    "max_papers": {"type": "integer", "minimum": 1, "maximum": 100, "default": DEFAULT_MAX_PAPERS, "description": "Maximum local candidate Works (1-100; default 5)."},
                    "max_calls": {"type": "integer", "minimum": 0, "maximum": 1000, "default": RESEARCH_DEFAULT_MAX_CALLS, "description": "Run-wide extractor + verifier provider call budget (0-1000; default 8)."},
                    "max_tokens": {"type": "integer", "minimum": 1, "default": RESEARCH_DEFAULT_MAX_TOKENS, "description": "Run-wide prompt+response token budget in UTF-8 bytes (default 65536)."},
                    "max_seconds": {"type": "number", "exclusiveMinimum": 0, "default": DEFAULT_MAX_SECONDS, "description": "Run-wide wall-clock budget in seconds (positive; default 120)."},
                    "k": {"type": "integer", "minimum": 1, "maximum": MAX_K, "default": DEFAULT_K, "description": "Passages per Work and round (1-100; default 5)."},
                    "call_timeout": {"type": "number", "exclusiveMinimum": 0, "default": DEFAULT_CALL_TIMEOUT_SECONDS, "description": "Per-provider-call timeout in seconds (positive; default 30)."},
                    "provider": {"type": "string", "enum": provider_choices, "default": "fake", "description": "Extraction provider: fake (offline default) or openai-compatible (explicit network)."},
                    "model": _optional_string("Extraction model label/pass-through."),
                    "verifier_provider": {"type": "string", "enum": ["fake"], "default": "fake", "description": "Verifier provider: only the offline abstaining fake is available."},
                    "verifier_model": _optional_string("Verifier model label recorded with each relation."),
                    "external": {"type": "boolean", "default": False, "description": "Explicit opt-in to OpenAlex discovery/citation lookup; default false means no network call."},
                },
                required=("question",),
            ),
            read_only=False,
            idempotent=False,
        ),
        ToolDefinition(
            name="get_run",
            description=(
                "Read a persisted T18 research run, its full evidence package and artifacts "
                "from the local ARLE database. Read-only. Returns the T06 envelope. Structured "
                "errors: invalid_arguments, invalid_run_id, research_run_not_found, "
                "database_not_configured, database_in_git_repo, database_error, migration_error."
            ),
            input_schema=_object_schema(
                {"run_id": _string("run_id returned by research.")},
                required=("run_id",),
            ),
        ),
    ]
    _attach_error_codes(definitions)
    return tuple(definitions)


# Schema violations name the same stable T06/T14/T15/T16/T17/T18 error code a
# CLI user would see for that field.  The custom keyword is descriptive JSON
# Schema metadata; clients and the SDK ignore unknown keywords.
_ERROR_CODE_FIELDS: dict[str, dict[str, str]] = {
    "search_papers": {"query": "invalid_query", "limit": "invalid_limit"},
    "search_passages": {
        "query": "invalid_query",
        "k": "invalid_k",
        "work_id": "invalid_work_id",
        "section": "invalid_section",
    },
    "citation_neighbors": {
        "openalex_id": "invalid_openalex_id",
        "direction": "invalid_direction",
        "limit": "invalid_limit",
        "depth": "invalid_depth",
    },
    "extract": {
        "question": "invalid_question",
        "work_id": "invalid_work_id",
        "k": "invalid_k",
        "max_tokens": "invalid_max_tokens",
        "timeout": "invalid_timeout",
        "max_calls": "invalid_max_calls",
        "provider": "invalid_provider",
    },
    "verify_claim": {
        "request": "invalid_verification_request",
        "timeout": "invalid_timeout",
        "max_tokens": "invalid_max_tokens",
        "provider": "invalid_provider",
    },
    "compare": {"claim_ids": "invalid_claims", "question": "invalid_question"},
    "render_citations": {"style": "invalid_style"},
    "research": {
        "question": "invalid_question",
        "max_papers": "invalid_max_papers",
        "max_calls": "invalid_max_calls",
        "max_tokens": "invalid_max_tokens",
        "max_seconds": "invalid_max_seconds",
        "k": "invalid_k",
        "call_timeout": "invalid_timeout",
        "provider": "invalid_provider",
        "verifier_provider": "invalid_provider",
    },
    "get_run": {"run_id": "invalid_run_id"},
}


def _attach_error_codes(definitions: Sequence[ToolDefinition]) -> None:
    for definition in definitions:
        for prop, code in _ERROR_CODE_FIELDS.get(definition.name, {}).items():
            definition.input_schema["properties"][prop]["x-arle-error-code"] = code


TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = _build_tool_definitions()
TOOLS: dict[str, ToolDefinition] = {item.name: item for item in TOOL_DEFINITIONS}


def tool_names() -> tuple[str, ...]:
    """The exact ordered MCP tool names published by this server."""
    return tuple(item.name for item in TOOL_DEFINITIONS)


def list_tools() -> list[dict[str, object]]:
    """Return plain JSON MCP tool documents (name, description, inputSchema, ...)."""
    return [item.to_mcp_dict() for item in TOOL_DEFINITIONS]


# ---------------------------------------------------------------------------
# JSON Schema validation (stdlib only)
# ---------------------------------------------------------------------------


def _json_type_name(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(value: object, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        # JSON integers are arbitrary precision, so never coerce them through
        # float here (10**400 would raise OverflowError and escape validation).
        # Finite floats are accepted; non-finite floats are not JSON numbers.
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, float) and math.isfinite(value)
    if type_name == "null":
        return value is None
    return False


def _validate_value(
    value: object,
    schema: Mapping[str, Any],
    path: str,
    inherited_code: str,
    errors: list[tuple[str, str]],
) -> None:
    code = str(schema.get("x-arle-error-code", inherited_code))
    type_spec = schema.get("type")
    if type_spec is not None:
        allowed = [type_spec] if isinstance(type_spec, str) else list(type_spec)
        if not any(_matches_type(value, name) for name in allowed):
            errors.append(
                (
                    code,
                    f"{path}: expected {' or '.join(allowed)}, got {_json_type_name(value)}",
                )
            )
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append((code, f"{path}: value is not one of the allowed choices"))
        return
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                required_code = str(
                    properties.get(key, {}).get("x-arle-error-code", code)
                )
                errors.append((required_code, f"{path}.{key}: required property is missing"))
        extra = [key for key in value if key not in properties]
        if extra and schema.get("additionalProperties") is False:
            for key in extra:
                errors.append((code, f"{path}.{key}: unexpected property"))
        for key, item in value.items():
            child = properties.get(key)
            if child is not None:
                _validate_value(item, child, f"{path}.{key}", code, errors)
        return
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append((code, f"{path}: expected at least {schema['minItems']} item(s)"))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append((code, f"{path}: expected at most {schema['maxItems']} item(s)"))
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                _validate_value(item, items, f"{path}[{index}]", code, errors)
        return
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append((code, f"{path}: string is shorter than {schema['minLength']}"))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append((code, f"{path}: string is longer than {schema['maxLength']}"))
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, value) is None:
            errors.append((code, f"{path}: does not match the required pattern"))
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append((code, f"{path}: is less than the minimum {schema['minimum']}"))
        if "maximum" in schema and value > schema["maximum"]:
            errors.append((code, f"{path}: is greater than the maximum {schema['maximum']}"))
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errors.append(
                (code, f"{path}: must be greater than {schema['exclusiveMinimum']}")
            )
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            errors.append(
                (code, f"{path}: must be less than {schema['exclusiveMaximum']}")
            )
        if isinstance(value, float):
            if not math.isfinite(value):
                errors.append((code, f"{path}: must be a finite number"))
        elif abs(value) > sys.float_info.max:
            # The core numeric limits convert timeouts/budgets to IEEE-754
            # floats.  Compare as integers here so an out-of-range JSON integer
            # becomes a structured invalid value instead of an OverflowError.
            errors.append(
                (code, f"{path}: number magnitude exceeds the finite float range")
            )


def _argument_errors(
    definition: ToolDefinition, arguments: Mapping[str, object]
) -> list[tuple[str, str]]:
    errors: list[tuple[str, str]] = []
    _validate_value(
        arguments, definition.input_schema, "arguments", "invalid_arguments", errors
    )
    return errors


def _prepare_arguments(
    definition: ToolDefinition, arguments: Mapping[str, object]
) -> dict[str, object]:
    prepared = dict(arguments)
    for name, spec in definition.input_schema.get("properties", {}).items():
        if name not in prepared and "default" in spec:
            prepared[name] = spec["default"]
    return prepared


# ---------------------------------------------------------------------------
# Tool dispatch: each handler adapts validated MCP arguments to an existing
# typed core contract.  No algorithm is reimplemented here.
# ---------------------------------------------------------------------------


def _handle_search_papers(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..catalog import search_works
    from ..db import use_database

    query = str(arguments["query"])
    limit = int(arguments["limit"])
    with use_database(db_path) as connection:
        works, total = search_works(connection, query, limit)
    data = {
        "query": query.strip(),
        "limit": limit,
        "total": total,
        "works": [work.to_dict() for work in works],
    }
    return data, []


def _handle_search_passages(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..db import use_database
    from ..retrieval.bm25 import search_passages as search_passages_core

    with use_database(db_path) as connection:
        outcome = search_passages_core(
            connection,
            arguments["query"],  # type: ignore[arg-type]
            k=arguments["k"],  # type: ignore[arg-type]
            work_id=arguments.get("work_id"),  # type: ignore[arg-type]
            section=arguments.get("section"),  # type: ignore[arg-type]
        )
    return outcome.to_dict(), []


def _handle_extract(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..analysis.extract import ExtractionLimits, extract_claims
    from ..db import use_database
    from ..providers.generation import build_provider

    provider = build_provider(
        str(arguments["provider"]), model=arguments.get("model")  # type: ignore[arg-type]
    )
    limits = ExtractionLimits(
        k=arguments["k"],  # type: ignore[arg-type]
        max_tokens=arguments["max_tokens"],  # type: ignore[arg-type]
        timeout_seconds=arguments["timeout"],  # type: ignore[arg-type]
        max_calls=arguments["max_calls"],  # type: ignore[arg-type]
    )
    with use_database(db_path) as connection:
        outcome = extract_claims(
            connection,
            arguments["question"],  # type: ignore[arg-type]
            arguments["work_id"],  # type: ignore[arg-type]
            provider=provider,
            limits=limits,
        )
    return outcome.to_dict(), []


def _handle_verify_claim(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..analysis.verify import (
        VerificationLimits,
        build_verifier_provider,
        validate_verification_request,
        verify_claim as verify_claim_core,
    )
    from ..db import use_database

    request = validate_verification_request(arguments["request"])
    provider = build_verifier_provider(
        str(arguments["provider"]), model=arguments.get("model")  # type: ignore[arg-type]
    )
    limits = VerificationLimits(
        timeout_seconds=arguments["timeout"],  # type: ignore[arg-type]
        max_tokens=arguments["max_tokens"],  # type: ignore[arg-type]
    )
    with use_database(db_path) as connection:
        outcome = verify_claim_core(
            connection,
            request,
            provider=provider,
            model=arguments.get("model"),  # type: ignore[arg-type]
            limits=limits,
        )
    return outcome.data, list(outcome.warnings)


def _handle_get_evidence(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..analysis.verify import get_evidence as get_evidence_core
    from ..db import use_database

    with use_database(db_path) as connection:
        data = get_evidence_core(connection, arguments["evidence_id"])  # type: ignore[arg-type]
    return data, []


def _handle_compare(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..analysis.compare import compare_claims
    from ..db import use_database

    with use_database(db_path) as connection:
        data = compare_claims(
            connection,
            arguments["claim_ids"],  # type: ignore[arg-type]
            arguments["question"],  # type: ignore[arg-type]
        )
    return data, []


def _handle_render_citations(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..citations import render_citations
    from ..db import use_database

    with use_database(db_path) as connection:
        exported = render_citations(
            connection,
            arguments["work_ids"],  # type: ignore[arg-type]
            arguments["style"],  # type: ignore[arg-type]
        )
    return exported.data, list(exported.warnings)


def _handle_citation_neighbors(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..providers import openalex_citations

    # Deliberately no database access: T13 citation lookup is network-only.
    result = openalex_citations.citation_neighbors(
        arguments["openalex_id"],
        direction=arguments["direction"],
        limit=arguments["limit"],
        depth=arguments["depth"],
    )
    return result.to_dict(), []


def _handle_research(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..analysis.verify import build_verifier_provider
    from ..db import use_database
    from ..providers.generation import build_provider
    from ..research import ResearchLimits, run_research

    extraction_provider = build_provider(
        str(arguments["provider"]), model=arguments.get("model")  # type: ignore[arg-type]
    )
    verification_provider = build_verifier_provider(
        str(arguments["verifier_provider"])
    )
    limits = ResearchLimits(
        max_papers=arguments["max_papers"],  # type: ignore[arg-type]
        max_calls=arguments["max_calls"],  # type: ignore[arg-type]
        max_tokens=arguments["max_tokens"],  # type: ignore[arg-type]
        max_seconds=arguments["max_seconds"],  # type: ignore[arg-type]
        k=arguments["k"],  # type: ignore[arg-type]
        call_timeout_seconds=arguments["call_timeout"],  # type: ignore[arg-type]
    )
    with use_database(db_path) as connection:
        outcome = run_research(
            connection,
            arguments["question"],  # type: ignore[arg-type]
            limits=limits,
            extraction_provider=extraction_provider,
            verification_provider=verification_provider,
            extraction_model=arguments.get("model"),  # type: ignore[arg-type]
            verifier_model=arguments.get("verifier_model"),  # type: ignore[arg-type]
            external=bool(arguments["external"]),
        )
    return outcome.package, list(outcome.warnings)


def _handle_get_run(
    arguments: Mapping[str, object], db_path: str | None
) -> tuple[object, list[dict[str, str]]]:
    from ..db import use_database
    from ..research import get_research_run

    with use_database(db_path) as connection:
        data = get_research_run(connection, arguments["run_id"])  # type: ignore[arg-type]
    return data, []


_HANDLERS: dict[str, Any] = {
    "search_papers": _handle_search_papers,
    "search_passages": _handle_search_passages,
    "get_evidence": _handle_get_evidence,
    "citation_neighbors": _handle_citation_neighbors,
    "extract": _handle_extract,
    "verify_claim": _handle_verify_claim,
    "compare": _handle_compare,
    "render_citations": _handle_render_citations,
    "research": _handle_research,
    "get_run": _handle_get_run,
}


def _error_envelope(code: str, message: str) -> dict[str, object]:
    return as_envelope(failure(code, message))


def call_tool(
    name: str,
    arguments: Mapping[str, object] | None = None,
    *,
    db_path: str | None = None,
) -> dict[str, object]:
    """Run one MCP tool call and always return a T06 envelope dict.

    Expected failures (unknown tool, schema violation, ``ArleError`` from a core
    contract, SQLite errors) never raise: they come back in ``errors`` with a
    stable machine code.  The MCP adapter sets ``isError`` from that list.
    """
    definition = TOOLS.get(name) if isinstance(name, str) else None
    if definition is None:
        available = ", ".join(tool_names())
        return _error_envelope(
            "unknown_tool", f"Unknown tool {name!r}. Available tools: {available}."
        )
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        return _error_envelope(
            "invalid_arguments", "arguments must be a JSON object of named parameters."
        )
    try:
        errors = _argument_errors(definition, arguments)
    except Exception as exc:  # noqa: BLE001 - validation must stay structured
        return _error_envelope(
            "invalid_arguments",
            f"Could not validate arguments for tool {name!r}: "
            f"{type(exc).__name__}: {exc}",
        )
    if errors:
        diagnostics = [{"code": code, "message": message} for code, message in errors]
        from ..envelope import CommandResult

        return as_envelope(CommandResult(data=None, warnings=[], errors=diagnostics))
    prepared = _prepare_arguments(definition, arguments)
    try:
        data, warnings = _HANDLERS[name](prepared, db_path)
    except ArleError as exc:
        return _error_envelope(exc.code, exc.message)
    except sqlite3.Error as exc:
        return _error_envelope("database_error", str(exc))
    except Exception as exc:  # noqa: BLE001 - every failure must stay structured
        return _error_envelope("internal_error", f"{type(exc).__name__}: {exc}")
    return as_envelope(success(data, warnings=list(warnings or [])))


SERVER_INSTRUCTIONS = (
    "ARLE Literature tools over a local ARLE SQLite catalog. Every tool returns "
    "the T06 JSON envelope {schema_version, data, warnings, errors}; failures set "
    "isError=true and keep the same structured envelope. The database comes only "
    "from the launcher --db option or ARLE_DB; tools never accept filesystem paths "
    "or commands and never write Git files. Default providers are deterministic "
    "offline fakes; citation_neighbors, provider=openai-compatible and "
    "external=true are explicit network options."
)


def _load_sdk():
    # The repository-wide import guard requires the source tree to import only the
    # standard library at the AST level, so optional SDK modules are loaded via
    # importlib (the same pattern as the optional PDF parser).
    try:
        anyio = importlib.import_module("anyio")
        mcp_types = importlib.import_module("mcp.types")
        Server = importlib.import_module("mcp.server").Server
        stdio_server = importlib.import_module("mcp.server.stdio").stdio_server
    except ImportError as exc:
        raise ArleError("mcp_dependency_missing", MISSING_MCP_MESSAGE) from exc
    return anyio, mcp_types, Server, stdio_server


def _to_sdk_tool(definition: ToolDefinition, mcp_types: Any) -> Any:
    return mcp_types.Tool(
        name=definition.name,
        title=definition.title,
        description=definition.description,
        inputSchema=definition.input_schema,
        outputSchema=ENVELOPE_OUTPUT_SCHEMA,
        annotations=mcp_types.ToolAnnotations(**definition.annotations()),
    )


def _to_call_tool_result(envelope: dict[str, object], mcp_types: Any) -> Any:
    try:
        text = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    except Exception as exc:  # noqa: BLE001 - keep every failure structured
        envelope = _error_envelope(
            "internal_error", f"Cannot serialize tool result: {type(exc).__name__}: {exc}"
        )
        text = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return mcp_types.CallToolResult(
        content=[mcp_types.TextContent(type="text", text=text)],
        structuredContent=envelope,
        isError=bool(envelope.get("errors")),
    )


def create_server(db_path: str | None = None):
    """Create the official MCP SDK Server that publishes the ARLE tools."""
    anyio, mcp_types, Server, _stdio_server = _load_sdk()
    to_thread = importlib.import_module("anyio.to_thread")

    server = Server(SERVER_NAME, version=__version__, instructions=SERVER_INSTRUCTIONS)

    @server.list_tools()
    async def _list_tools():
        return [_to_sdk_tool(definition, mcp_types) for definition in TOOL_DEFINITIONS]

    @server.call_tool(validate_input=False)
    async def _call_tool(name: str, arguments: dict[str, object] | None):
        # Sync core contracts run in a worker thread so the stdio event loop stays
        # responsive during long research calls.  The handler always returns a
        # structured envelope, including for unknown tools and invalid arguments.
        envelope = await to_thread.run_sync(
            partial(call_tool, name, arguments, db_path=db_path)
        )
        return _to_call_tool_result(envelope, mcp_types)

    return server


def run_stdio(db_path: str | None = None) -> None:
    """Serve the ARLE Literature tools over the official MCP SDK stdio transport.

    stdout carries only MCP JSON-RPC protocol messages.  Diagnostics go to stderr.
    Raises ``mcp_dependency_missing`` before any protocol traffic when the optional
    MCP SDK is not installed.
    """
    anyio, _mcp_types, _Server, stdio_server = _load_sdk()
    server = create_server(db_path)

    async def _main():
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )

    try:
        anyio.run(_main)
    except (KeyboardInterrupt, SystemExit):
        raise
    except Exception:
        import sys
        import traceback

        traceback.print_exc(file=sys.stderr)
        raise SystemExit(1) from None


__all__ = [
    "ENVELOPE_OUTPUT_SCHEMA",
    "MISSING_MCP_MESSAGE",
    "SERVER_INSTRUCTIONS",
    "SERVER_NAME",
    "TOOL_DEFINITIONS",
    "TOOL_SCHEMA_VERSION",
    "TOOLS",
    "ToolDefinition",
    "call_tool",
    "create_server",
    "list_tools",
    "run_stdio",
    "tool_names",
]