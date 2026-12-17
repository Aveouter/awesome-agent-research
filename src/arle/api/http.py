"""ARLE T19: versioned local HTTP API over the existing T06 JSON envelope.

Only the Python standard library is used (ThreadingHTTPServer).  The server
binds loopback by default, accepts a bounded JSON body, and exposes the
existing search/verify/research commands without any path or provider input.
"""
from __future__ import annotations

import ipaddress
import json
import os
import sqlite3
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from ..analysis.extract import CLAIM_KINDS, FIELD_STATUSES, SCOPE_FIELDS
from ..analysis.verify import (
    ACCESS_STATUSES,
    DEFAULT_MAX_TOKENS as VERIFY_DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_SECONDS as VERIFY_DEFAULT_TIMEOUT,
    RELATIONS,
    VerificationLimits,
    build_verifier_provider,
    verify_claim,
)
from ..catalog import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT, search_works
from ..db import resolve_database_path, use_database
from ..envelope import failure, render, success
from ..errors import ArleError
from ..providers.generation import build_provider
from ..research import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    DEFAULT_MAX_CALLS,
    DEFAULT_MAX_PAPERS,
    DEFAULT_MAX_SECONDS,
    DEFAULT_MAX_TOKENS as RESEARCH_DEFAULT_MAX_TOKENS,
    ResearchLimits,
    get_research_run,
    run_research,
)
from ..retrieval.bm25 import DEFAULT_K, MAX_K, search_passages

API_VERSION = "v1"
OPENAPI_VERSION = "3.1.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 1024 * 1024
# A bounded discard lets an ordinary client finish sending an over-limit body
# before the 413 response; without it Windows can abort the connection before
# the client reads the response.  The JSON limit itself is still MAX_BODY_BYTES.
_MAX_DRAIN_BYTES = 16 * MAX_BODY_BYTES
_MAX_CONTENT_LENGTH_DIGITS = 20

_NOT_FOUND_CODES = frozenset(
    {"work_not_found", "research_run_not_found", "claim_not_found", "evidence_not_found"}
)
# Only these core validation failures are client errors.  Everything else a
# core function can raise (database_error, migration_error, research_run_corrupt,
# unknown codes) is a server-side failure and must not be reported as HTTP 400.
_CLIENT_ERROR_CODES = frozenset(
    {
        "invalid_request",
        "invalid_query",
        "invalid_limit",
        "invalid_k",
        "invalid_work_id",
        "invalid_section",
        "invalid_verification_request",
        "invalid_question",
        "invalid_max_papers",
        "invalid_max_calls",
        "invalid_max_tokens",
        "invalid_max_seconds",
        "invalid_timeout",
    }
)


def _parse_content_length(value: str) -> int:
    """Parse one Content-Length without non-ASCII digits or huge int strings."""
    text = value.strip()
    if (
        not text
        or len(text) > _MAX_CONTENT_LENGTH_DIGITS
        or not text.isascii()
        or not text.isdecimal()
    ):
        raise HttpError(
            400,
            "invalid_content_length",
            "Content-Length must be an ASCII decimal integer with at most %d digits."
            % _MAX_CONTENT_LENGTH_DIGITS,
        )
    try:
        return int(text, 10)
    except (ValueError, OverflowError):
        raise HttpError(
            400, "invalid_content_length", "Content-Length is not a valid integer."
        ) from None


class HttpError(Exception):
    """A transport-level HTTP failure that is still rendered as T06 envelope."""

    def __init__(self, status: int, code: str, message: str, *, headers=None) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.headers = dict(headers or {})


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _reject_json_constant(value: str):
    raise ValueError("invalid JSON constant: " + value)


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON object key: %r" % (key,))
        obj[key] = value
    return obj


def _parse_json_object(raw: bytes) -> dict:
    try:
        text = raw.decode("utf-8-sig")
        payload = json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_no_duplicate_keys,
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise HttpError(400, "invalid_json", "Request body is not valid UTF-8 JSON: %s" % exc)
    if not isinstance(payload, dict):
        raise HttpError(400, "invalid_request", "Request body must be a JSON object.")
    return payload


def _reject_unknown_fields(payload: dict, allowed: frozenset[str]) -> None:
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        raise ArleError(
            "invalid_request",
            "Unknown request field(s): " + ", ".join(unknown),
        )


def _is_loopback_host(host: str) -> bool:
    text = host.strip()
    if text.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(text.strip("[]")).is_loopback
    except ValueError:
        return False


def _validate_host(host: object, allow_non_loopback: bool) -> str:
    if not isinstance(host, str) or not host.strip():
        raise ArleError("invalid_host", "host must be a non-empty bind address")
    text = host.strip()
    if not allow_non_loopback and not _is_loopback_host(text):
        raise ArleError(
            "invalid_host",
            "Refusing to bind a non-loopback address without --allow-non-loopback; "
            "the API has no authentication or TLS.",
        )
    return text


def _validate_port(port: object) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ArleError("invalid_port", "port must be an integer between 0 and 65535")
    return port


# ---------------------------------------------------------------------------
# Fixed OpenAPI 3.1 contract
# ---------------------------------------------------------------------------


def _ref(name: str) -> dict:
    return {"$ref": "#/components/schemas/" + name}


def _object(properties: dict, required=None, *, description=None, additional=False) -> dict:
    schema = {
        "type": "object",
        "properties": properties,
        "additionalProperties": additional,
    }
    if required is not None:
        schema["required"] = list(required)
    if description:
        schema["description"] = description
    return schema


def _array(items: dict, *, description=None) -> dict:
    schema = {"type": "array", "items": items}
    if description:
        schema["description"] = description
    return schema


def _nullable_string(*, min_length=1) -> dict:
    return {"type": ["string", "null"], "minLength": min_length}


def _string_enum(values) -> dict:
    return {"type": "string", "enum": list(values)}


def _success_response(description: str, data_schema: dict) -> dict:
    return {
        "description": description,
        "content": {
            "application/json": {
                "schema": {
                    "allOf": [
                        _ref("Envelope"),
                        {
                            "type": "object",
                            "properties": {
                                "data": data_schema,
                                "errors": {"type": "array", "maxItems": 0},
                            },
                        },
                    ]
                }
            }
        },
    }


def _error_response(description: str) -> dict:
    return {
        "description": description,
        "content": {
            "application/json": {"schema": _ref("ErrorEnvelope")}
        },
    }


def _request_body(schema_name: str) -> dict:
    return {
        "required": True,
        "description": (
            "JSON object; the whole request body must be at most %d bytes. "
            "Unknown fields are rejected with 400 invalid_request."
            % MAX_BODY_BYTES
        ),
        "content": {"application/json": {"schema": _ref(schema_name)}},
    }


def _responses(success_data: str, *, not_found: bool = False) -> dict:
    responses = {
        "200": _success_response(
            "T06 success envelope. schema_version is 1.0, errors is empty."
            if success_data
            else "The fixed OpenAPI document (not wrapped in the T06 envelope).",
            _ref(success_data) if success_data else {"type": "object"},
        ),
        "400": _error_response(
            "T06 error envelope: invalid JSON, unknown field, invalid argument "
            "or unsupported query string."
        ),
        "403": _error_response(
            "T06 error envelope invalid_host: the Host header must name the "
            "actual loopback authority (including the server port)."
        ),
        "405": _error_response("Method not allowed for this route; see the Allow header."),
        "500": _error_response(
            "T06 error envelope: server-side database_error, migration_error, "
            "research_run_corrupt or internal_error."
        ),
    }
    if not_found:
        responses["404"] = _error_response(
            "T06 error envelope: not_found, work_not_found or research_run_not_found."
        )
    return responses


def _make_openapi() -> dict:
    scope_properties = {
        name: _nullable_string() for name in SCOPE_FIELDS
    }
    schemas = {
        "Diagnostic": _object(
            {
                "code": {"type": "string", "minLength": 1},
                "message": {"type": "string"},
            },
            ["code", "message"],
        ),
        "Envelope": _object(
            {
                "schema_version": {"const": "1.0"},
                "data": {},
                "warnings": _array(_ref("Diagnostic")),
                "errors": _array(_ref("Diagnostic")),
            },
            ["schema_version", "data", "warnings", "errors"],
            description="The shared T06 JSON response envelope.",
        ),
        "ErrorEnvelope": {
            "allOf": [
                _ref("Envelope"),
                {
                    "type": "object",
                    "properties": {
                        "data": {"type": "null"},
                        "errors": {"type": "array", "minItems": 1},
                    },
                },
            ]
        },
        "Work": _object(
            {
                "work_id": {"type": "string"},
                "title": {"type": "string"},
                "year": {"type": ["integer", "null"], "minimum": 1000, "maximum": 2999},
                "aliases": _array({"type": "string"}, description="canonical alias first"),
                "repo_paper_id": {"type": ["string", "null"]},
            },
            ["work_id", "title", "year", "aliases", "repo_paper_id"],
        ),
        "SearchPapersRequest": _object(
            {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Case-insensitive substring, trimmed; blank is invalid_query.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SEARCH_LIMIT,
                    "default": DEFAULT_SEARCH_LIMIT,
                },
            },
            ["query"],
        ),
        "SearchPapersData": _object(
            {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
                "total": {"type": "integer", "minimum": 0},
                "works": _array(_ref("Work")),
            },
            ["query", "limit", "total", "works"],
        ),
        "PassageHit": _object(
            {
                "work_id": {"type": "string"},
                "version_id": {"type": "string"},
                "passage_id": {"type": "string"},
                "section": {"type": ["string", "null"]},
                "ordinal": {"type": "integer"},
                "locator": {"type": "object"},
                "score": {"type": "number"},
            },
            ["work_id", "version_id", "passage_id", "section", "ordinal", "locator", "score"],
        ),
        "SearchPassagesRequest": _object(
            {
                "query": {"type": "string", "minLength": 1},
                "k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_K,
                    "default": DEFAULT_K,
                },
                "work_id": _nullable_string(),
                "section": _nullable_string(),
            },
            ["query"],
        ),
        "SearchPassagesData": _object(
            {
                "query": {"type": "string"},
                "k": {"type": "integer"},
                "work_id": {"type": ["string", "null"]},
                "section": {"type": ["string", "null"]},
                "total": {"type": "integer", "minimum": 0},
                "results": _array(_ref("PassageHit")),
            },
            ["query", "k", "work_id", "section", "total", "results"],
        ),
        "ClaimScopeInput": _object(
            {name: _nullable_string() for name in SCOPE_FIELDS},
            list(SCOPE_FIELDS),
            additional=False,
        ),
        "ClaimFieldInput": _object(
            {
                "name": {"type": "string", "minLength": 1},
                "value": {"type": ["string", "number", "boolean", "null"]},
                "evidence_ids": _array({"type": "string"}),
                "status": _string_enum(FIELD_STATUSES),
            },
            ["name", "value", "evidence_ids", "status"],
        ),
        "ClaimInput": _object(
            {
                "claim_id": {"type": "string", "minLength": 1},
                "kind": _string_enum(CLAIM_KINDS),
                "proposition": {"type": "string", "minLength": 1},
                "scope": _ref("ClaimScopeInput"),
                "fields": _array(_ref("ClaimFieldInput")),
                "evidence_ids": _array({"type": "string"}),
                "assessment": {"type": "string", "description": "Ignored by T15; kept for request compatibility."},
            },
            ["claim_id", "kind", "proposition", "scope", "fields", "evidence_ids", "assessment"],
        ),
        "EvidenceInput": _object(
            {
                "evidence_id": {"type": "string", "minLength": 1},
                "work_id": {"type": "string", "minLength": 1},
                "version_id": {"type": "string", "minLength": 1},
                "locator": {"type": "object"},
                "content_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "access_status": _string_enum(ACCESS_STATUSES),
            },
            ["evidence_id", "work_id", "version_id", "locator", "content_sha256", "access_status"],
        ),
        "VerificationRequest": _object(
            {
                "schema_version": {"const": "1.0"},
                "work_id": {"type": "string", "minLength": 1},
                "claim": _ref("ClaimInput"),
                "evidence": _array(_ref("EvidenceInput")),
            },
            ["schema_version", "work_id", "claim", "evidence"],
            description="The same strict request object accepted by CLI verify-claim --input.",
        ),
        "VerifyClaimRequest": _object(
            {
                "request": _ref("VerificationRequest"),
                "max_tokens": {
                    "type": "integer",
                    "minimum": 1,
                    "default": VERIFY_DEFAULT_MAX_TOKENS,
                },
                "timeout": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "default": VERIFY_DEFAULT_TIMEOUT,
                    "description": "Per-provider-call timeout in seconds.",
                },
            },
            ["request"],
        ),
        "EvidenceSnapshot": _object(
            {
                "work_id": {"type": "string"},
                "version_id": {"type": "string"},
                "section": {"type": ["string", "null"]},
                "ordinal": {"type": "integer"},
                "locator": {"type": "object"},
                "content_sha256": {"type": "string"},
                "access_status": _string_enum(ACCESS_STATUSES),
                "text": {"type": "string"},
                "checked_at": {"type": "string"},
            },
            [
                "work_id",
                "version_id",
                "section",
                "ordinal",
                "locator",
                "content_sha256",
                "access_status",
                "text",
                "checked_at",
            ],
        ),
        "StoredClaim": _object(
            {
                "claim_id": {"type": "string"},
                "work_id": {"type": "string"},
                "source_claim_id": {"type": "string"},
                "kind": {"type": "string"},
                "proposition": {"type": "string"},
                "scope": _ref("ClaimScopeInput"),
                "fields": _array(_ref("ClaimFieldInput")),
                "assessment": _string_enum(RELATIONS),
                "reason": {"type": "string"},
                "evidence_ids": _array({"type": "string"}),
                "checked_at": {"type": "string"},
                "provider": {"type": "string"},
                "model": {"type": "string"},
                "version": {"type": "string"},
            },
            [
                "claim_id",
                "work_id",
                "source_claim_id",
                "kind",
                "proposition",
                "scope",
                "fields",
                "assessment",
                "reason",
                "evidence_ids",
                "checked_at",
                "provider",
                "model",
                "version",
            ],
        ),
        "StoredEvidence": _object(
            {
                "evidence_id": {"type": "string"},
                "relation": _string_enum(RELATIONS),
                "reason": {"type": "string"},
                "checked_at": {"type": "string"},
                "provider": {"type": "string"},
                "model": {"type": "string"},
                "version": {"type": "string"},
                "snapshot": {
                    "anyOf": [_ref("EvidenceSnapshot"), {"type": "null"}]
                },
            },
            [
                "evidence_id",
                "relation",
                "reason",
                "checked_at",
                "provider",
                "model",
                "version",
                "snapshot",
            ],
        ),
        "CheckRecord": _object(
            {
                # T15 claim-level checks (e.g. numeric grounding) really carry
                # evidence_id: null.  It is still a required key for all checks.
                "evidence_id": {"type": ["string", "null"]},
                "check": {"type": "string"},
                "ok": {"type": "boolean"},
                "code": {"type": "string"},
                "reason": {"type": "string"},
                "checked_at": {"type": "string"},
            },
            ["evidence_id", "check", "ok", "code", "reason", "checked_at"],
        ),
        "VerifyClaimData": _object(
            {
                "claim": _ref("StoredClaim"),
                "evidence": _array(_ref("StoredEvidence")),
                "checks": _array(_ref("CheckRecord")),
            },
            ["claim", "evidence", "checks"],
            description="The same data returned by CLI verify-claim.",
        ),
        "ResearchRequest": _object(
            {
                "question": {"type": "string", "minLength": 1},
                "max_papers": {
                    "type": "integer", "minimum": 1, "maximum": 100, "default": DEFAULT_MAX_PAPERS
                },
                "max_calls": {
                    "type": "integer", "minimum": 0, "maximum": 1000, "default": DEFAULT_MAX_CALLS
                },
                "max_tokens": {
                    "type": "integer", "minimum": 1, "default": RESEARCH_DEFAULT_MAX_TOKENS
                },
                "max_seconds": {
                    "type": "number", "exclusiveMinimum": 0, "default": DEFAULT_MAX_SECONDS
                },
                "k": {"type": "integer", "minimum": 1, "maximum": MAX_K, "default": DEFAULT_K},
                "call_timeout": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "default": DEFAULT_CALL_TIMEOUT_SECONDS,
                },
            },
            ["question"],
            description=(
                "The initial API is synchronous and always uses the deterministic offline "
                "fake extractor/verifier with external discovery disabled. Budget fields "
                "match the CLI research options and are echoed in execution.budgets."
            ),
        ),
        "ResearchPackage": _object(
            {
                "schema_version": {"const": "1.0"},
                "run_id": {"type": "string"},
                "question": {"type": "string"},
                "corpus_snapshot": {"type": "object"},
                "papers": _array({"type": "object"}),
                "claims": _array({"type": "object"}),
                "evidence": _array({"type": "object"}),
                "comparisons": {"type": ["object", "null"]},
                "citations": _array({"type": "object"}),
                "open_questions": _array({"type": "object"}),
                "search_protocol": {"type": "object"},
                "execution": {"type": "object"},
            },
            [
                "schema_version",
                "run_id",
                "question",
                "corpus_snapshot",
                "papers",
                "claims",
                "evidence",
                "comparisons",
                "citations",
                "open_questions",
                "search_protocol",
                "execution",
            ],
            description="The T18 evidence package, identical to CLI research data.",
        ),
        "ResearchRunSummary": _object(
            {
                "run_id": {"type": "string"},
                "schema_version": {"type": "string"},
                "question": {"type": "string"},
                "stop_reason": _string_enum(
                    ("completed", "insufficient_evidence", "budget_exhausted", "provider_error")
                ),
                "corpus_snapshot": {"type": "object"},
                "created_at": {"type": "string"},
            },
            ["run_id", "schema_version", "question", "stop_reason", "corpus_snapshot", "created_at"],
        ),
        "ResearchArtifact": _object(
            {
                "artifact_id": {"type": "string"},
                "ordinal": {"type": "integer"},
                "kind": {"type": "string"},
                "content_sha256": {"type": "string"},
                "created_at": {"type": "string"},
                "content": {},
            },
            ["artifact_id", "ordinal", "kind", "content_sha256", "created_at", "content"],
        ),
        "ResearchRunData": _object(
            {
                "run": _ref("ResearchRunSummary"),
                "package": _ref("ResearchPackage"),
                "artifacts": _array(_ref("ResearchArtifact")),
            },
            ["run", "package", "artifacts"],
            description="The same data returned by CLI get-research-run / get-run.",
        ),
    }

    post_descriptions = {
        "/search-papers": (
            "search_papers",
            "Search the local Work catalog.",
            "SearchPapersRequest",
            "SearchPapersData",
            False,
            "Same data as CLI search-papers.",
        ),
        "/search-passages": (
            "search_passages",
            "Search active-version passages with BM25.",
            "SearchPassagesRequest",
            "SearchPassagesData",
            False,
            "Same data as CLI search-passages.",
        ),
        "/verify-claim": (
            "verify_claim",
            "Independently verify one claim and persist its evidence checks.",
            "VerifyClaimRequest",
            "VerifyClaimData",
            True,
            "Synchronous; body.request is the T15 verification request object. The verifier is the offline fake provider.",
        ),
        "/research": (
            "research",
            "Run a budgeted research question into an evidence package.",
            "ResearchRequest",
            "ResearchPackage",
            False,
            "Synchronous: the response is the complete package and its run is persisted for GET /runs/{id}.",
        ),
    }
    paths = {}
    for path, (operation_id, summary, request_schema, data_schema, not_found, description) in post_descriptions.items():
        paths[path] = {
            "post": {
                "operationId": operation_id,
                "summary": summary,
                "description": description,
                "requestBody": _request_body(request_schema),
                "responses": _responses(data_schema, not_found=not_found),
            }
        }
    # These statuses are common to all JSON request bodies.
    for path in post_descriptions:
        responses = paths[path]["post"]["responses"]
        responses["411"] = _error_response(
            "T06 error envelope length_required: POST requires Content-Length."
        )
        responses["413"] = _error_response(
            "T06 error envelope payload_too_large: the JSON body exceeds %d bytes."
            % MAX_BODY_BYTES
        )
        responses["415"] = _error_response(
            "T06 error envelope unsupported_media_type: POST requires exactly one "
            "Content-Type: application/json header."
        )

    paths["/runs/{id}"] = {
        "get": {
            "operationId": "get_run",
            "summary": "Read a persisted research run, its package and artifacts.",
            "description": "Same data as CLI get-research-run / get-run.",
            "parameters": [
                {
                    "name": "id",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string", "minLength": 1},
                    "description": (
                        "Opaque run_id returned by POST /research; it is looked up in "
                        "SQLite only and is never used as a filesystem path."
                    ),
                }
            ],
            "responses": {
                "200": _success_response(
                    "T06 success envelope wrapping ResearchRunData.", _ref("ResearchRunData")
                ),
                "400": _error_response(
                    "T06 error envelope invalid_request: query strings and path-encoded separators are not supported."
                ),
                "403": _error_response(
                    "T06 error envelope invalid_host: Host must name the actual loopback authority."
                ),
                "404": _error_response(
                    "T06 error envelope: not_found for a non-matching route, or research_run_not_found for an unknown run_id."
                ),
                "405": _error_response("Method not allowed; see Allow."),
                "500": _error_response(
                    "T06 error envelope: database_error, research_run_corrupt, migration_error or internal_error."
                ),
            },
        }
    }
    paths["/openapi.json"] = {
        "get": {
            "operationId": "get_openapi",
            "summary": "Read the fixed OpenAPI 3.1 contract.",
            "description": (
                "Returns the fixed document directly (not wrapped in the T06 envelope). "
                "API errors still use the T06 error envelope."
            ),
            "responses": {
                "200": {
                    "description": "The fixed OpenAPI 3.1 contract document.",
                    "content": {
                        "application/json": {
                            "schema": {"type": "object"}
                        }
                    },
                },
                "400": _error_response("T06 error envelope invalid_request: query strings are not supported."),
                "403": _error_response(
                    "T06 error envelope invalid_host: Host must name the actual loopback authority."
                ),
                "405": _error_response("Method not allowed; see Allow."),
                "500": _error_response("T06 error envelope: internal_error."),
            },
        }
    }
    return {
        "openapi": OPENAPI_VERSION,
        "info": {
            "title": "ARLE local HTTP API",
            "version": "1.0.0",
            "description": (
                "Versioned local API for the ARLE catalog, passage retrieval, claim "
                "verification and research evidence packages. All ordinary endpoints "
                "return the T06 envelope. The default bind is 127.0.0.1; non-loopback "
                "binding requires an explicit opt-in and there is no authentication or TLS. "
                "A loopback server requires a loopback Host authority with the actual port, "
                "POST requires Content-Type: application/json, and absolute-form request "
                "targets, query strings and fragments are rejected."
            ),
        },
        "x-arle-api-version": API_VERSION,
        "x-arle-default-host": DEFAULT_HOST,
        "x-arle-required-post-content-type": "application/json",
        "x-arle-loopback-host-names": ["localhost", "127.0.0.0/8", "::1"],
        "x-arle-max-body-bytes": MAX_BODY_BYTES,
        "x-arle-synchronous-research": True,
        "paths": paths,
        "components": {"schemas": schemas},
    }


OPENAPI_DOCUMENT = _make_openapi()
_OPENAPI_BYTES = (
    json.dumps(OPENAPI_DOCUMENT, ensure_ascii=False, separators=(",", ":")) + "\n"
).encode("utf-8")


# ---------------------------------------------------------------------------
# HTTP server and handler
# ---------------------------------------------------------------------------


class ArleHTTPServer(ThreadingHTTPServer):
    """A ThreadingHTTPServer carrying the resolved local DB path and options."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address,
        RequestHandlerClass,
        *,
        db_path: str,
        extraction_provider_factory=None,
        verification_provider_factory=None,
    ) -> None:
        self.db_path = db_path
        self.extraction_provider_factory = extraction_provider_factory
        self.verification_provider_factory = verification_provider_factory
        self.write_lock = threading.Lock()
        super().__init__(server_address, RequestHandlerClass)


class ArleRequestHandler(BaseHTTPRequestHandler):
    """Route v1 HTTP requests into the existing ARLE core functions."""

    protocol_version = "HTTP/1.1"
    server_version = "ARLE-HTTP/1.0"
    sys_version = ""
    timeout = 30

    def log_message(self, format, *args):  # noqa: A002 - required stdlib signature
        """Keep request logs quiet; the server deliberately never logs bodies."""

    # -- response helpers -------------------------------------------------
    def _send_bytes(self, status: int, payload: bytes, *, headers=None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-ARLE-API-Version", API_VERSION)
        self.send_header("Connection", "close")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    def _send_envelope(self, status: int, result, *, headers=None) -> None:
        payload = (render(result) + "\n").encode("utf-8")
        self._send_bytes(status, payload, headers=headers)

    def _send_error_envelope(self, status: int, code: str, message: str, *, headers=None) -> None:
        self._send_envelope(status, failure(code, message), headers=headers)

    def send_error(self, code, message=None, explain=None):
        """Even BaseHTTPRequestHandler-level errors keep the T06 envelope."""
        status = int(code)
        if status == 501:
            status = 405
        codes = {
            400: "invalid_request",
            404: "not_found",
            405: "method_not_allowed",
            413: "payload_too_large",
            414: "uri_too_long",
            431: "headers_too_large",
            505: "http_version_not_supported",
        }
        code = codes.get(status, "http_error")
        try:
            if not hasattr(self, "_body_consumed"):
                self._body_consumed = False
            self._drain_unread_body()
            text = message or HTTPStatus(status).phrase
            self._send_error_envelope(status, code, text)
        except Exception:
            pass

    def _drain_unread_body(self) -> None:
        """Discard a bounded, not-yet-read request body before closing.

        Closing a socket with unread request bytes can reset the connection
        before the client reads the error response.  Draining up to a fixed cap
        keeps ordinary oversized requests able to see the 413; larger senders
        are still bounded and the JSON body limit remains MAX_BODY_BYTES.
        """
        if getattr(self, "_body_consumed", True):
            return
        self._body_consumed = True
        headers = getattr(self, "headers", None)
        values = headers.get_all("Content-Length") if headers is not None else None
        if not values or len(values) != 1:
            return
        try:
            length = _parse_content_length(values[0])
        except HttpError:
            return
        remaining = min(length, _MAX_DRAIN_BYTES)
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, ValueError):
            pass

    # -- request helpers --------------------------------------------------
    def _validate_loopback_host_header(self) -> None:
        """Require one Host authority naming loopback and the bound port."""
        values = self.headers.get_all("Host") or []
        if len(values) != 1:
            raise HttpError(403, "invalid_host", "Exactly one Host header is required.")
        raw = values[0].strip()
        if not raw:
            raise HttpError(403, "invalid_host", "Host header must not be empty.")
        try:
            authority = urlsplit("//" + raw)
            hostname = authority.hostname
            port = authority.port
        except ValueError:
            raise HttpError(403, "invalid_host", "Host header is not a valid authority.") from None
        if (
            authority.username is not None
            or authority.password is not None
            or authority.path
            or authority.query
            or authority.fragment
            or hostname is None
        ):
            raise HttpError(403, "invalid_host", "Host header is not a valid authority.")
        if port is None:
            port = 80
        actual_port = int(self.server.server_address[1])
        if port != actual_port:
            raise HttpError(
                403,
                "invalid_host",
                "Host header port must equal the actual server port %d." % actual_port,
            )
        if hostname.lower() == "localhost":
            return
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            raise HttpError(
                403,
                "invalid_host",
                "Host must be localhost or a loopback IP literal on the actual port.",
            ) from None
        if not address.is_loopback:
            raise HttpError(
                403,
                "invalid_host",
                "Host must be localhost or a loopback IP literal on the actual port.",
            )

    def _require_json_content_type(self) -> None:
        values = self.headers.get_all("Content-Type") or []
        if len(values) != 1:
            raise HttpError(
                415,
                "unsupported_media_type",
                "POST requests require exactly one Content-Type: application/json header.",
            )
        media_type = values[0].split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise HttpError(
                415,
                "unsupported_media_type",
                "POST requests require Content-Type: application/json.",
            )

    def _read_json_object(self) -> dict:
        self._require_json_content_type()
        transfer_encoding = self.headers.get("Transfer-Encoding")
        if transfer_encoding and transfer_encoding.strip().lower() != "identity":
            raise HttpError(400, "invalid_request", "Transfer-Encoding is not supported; send Content-Length.")
        length_values = self.headers.get_all("Content-Length") or []
        if not length_values:
            raise HttpError(411, "length_required", "A Content-Length header is required for POST bodies.")
        if len(length_values) != 1:
            raise HttpError(
                400,
                "invalid_content_length",
                "Exactly one Content-Length header is required.",
            )
        length = _parse_content_length(length_values[0])
        if length > MAX_BODY_BYTES:
            raise HttpError(
                413,
                "payload_too_large",
                "JSON request body must not exceed %d bytes." % MAX_BODY_BYTES,
            )
        raw = self.rfile.read(length)
        self._body_consumed = True
        if len(raw) != length:
            raise HttpError(400, "incomplete_body", "Request body is shorter than Content-Length.")
        return _parse_json_object(raw)

    def _handle(self, method: str) -> None:
        self._body_consumed = False
        try:
            if _is_loopback_host(str(self.server.server_address[0])):
                self._validate_loopback_host_header()
            target = self.path
            request_parts = self.requestline.split()
            if (
                not target.startswith("/")
                or target.startswith("//")
                or (len(request_parts) >= 2 and request_parts[1].startswith("//"))
            ):
                raise HttpError(
                    400,
                    "invalid_request",
                    "Absolute-form and protocol-relative request targets are not supported.",
                )
            if "?" in target or "#" in target:
                raise HttpError(
                    400,
                    "invalid_request",
                    "Query strings and fragments are not supported; send a JSON body or a path id.",
                )
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc:
                raise HttpError(
                    400, "invalid_request", "Absolute-form request targets are not supported."
                )
            route = self._match_route(parsed.path)
            if route is None:
                raise HttpError(404, "not_found", "No API route matches this path.")
            allowed, handler_name, run_id = route
            if method != allowed:
                raise HttpError(
                    405,
                    "method_not_allowed",
                    "%s is not allowed for this path." % method,
                    headers={"Allow": allowed},
                )
            if handler_name == "openapi":
                self._send_bytes(200, _OPENAPI_BYTES)
                return
            if handler_name == "run":
                self._get_run(run_id)
                return
            if handler_name in {
                "search-papers",
                "search-passages",
                "verify-claim",
                "research",
            }:
                payload = self._read_json_object()
                if handler_name == "search-papers":
                    self._post_search_papers(payload)
                elif handler_name == "search-passages":
                    self._post_search_passages(payload)
                elif handler_name == "verify-claim":
                    self._post_verify_claim(payload)
                else:
                    self._post_research(payload)
                return
            raise HttpError(404, "not_found", "No API route matches this path.")
        except HttpError as exc:
            self._drain_unread_body()
            self._send_error_envelope(exc.status, exc.code, exc.message, headers=exc.headers)
        except ArleError as exc:
            self._drain_unread_body()
            if exc.code in _NOT_FOUND_CODES:
                status = 404
            elif exc.code in _CLIENT_ERROR_CODES:
                status = 400
            else:
                # database_error, migration_error, research_run_corrupt and
                # unknown core failures are server-side errors, never a 400.
                status = 500
            self._send_error_envelope(status, exc.code, exc.message)
        except sqlite3.Error as exc:
            self._drain_unread_body()
            self._send_error_envelope(500, "database_error", str(exc))
        except Exception as exc:  # noqa: BLE001 - one envelope for any unexpected failure
            self._drain_unread_body()
            self._send_error_envelope(500, "internal_error", "%s: %s" % (type(exc).__name__, exc))

    @staticmethod
    def _match_route(path: str):
        posting = {
            "/search-papers": "search-papers",
            "/search-passages": "search-passages",
            "/verify-claim": "verify-claim",
            "/research": "research",
        }
        if path in posting:
            return ("POST", posting[path], None)
        if path == "/openapi.json":
            return ("GET", "openapi", None)
        if path.startswith("/runs/"):
            raw_id = path[len("/runs/"):]
            if raw_id and "/" not in raw_id:
                return ("GET", "run", raw_id)
        return None

    # -- endpoint implementations ----------------------------------------
    def _post_search_papers(self, payload: dict) -> None:
        _reject_unknown_fields(payload, frozenset({"query", "limit"}))
        query = payload.get("query")
        limit = payload.get("limit", DEFAULT_SEARCH_LIMIT)
        with use_database(self.server.db_path) as connection:
            works, total = search_works(connection, query, limit)
        data = {
            "query": query.strip() if isinstance(query, str) else "",
            "limit": limit,
            "total": total,
            "works": [work.to_dict() for work in works],
        }
        self._send_envelope(200, success(data))

    def _post_search_passages(self, payload: dict) -> None:
        _reject_unknown_fields(
            payload, frozenset({"query", "k", "work_id", "section"})
        )
        with use_database(self.server.db_path) as connection:
            outcome = search_passages(
                connection,
                payload.get("query"),
                k=payload.get("k", DEFAULT_K),
                work_id=payload.get("work_id"),
                section=payload.get("section"),
            )
        self._send_envelope(200, success(outcome.to_dict()))

    def _post_verify_claim(self, payload: dict) -> None:
        _reject_unknown_fields(payload, frozenset({"request", "max_tokens", "timeout"}))
        limits = VerificationLimits(
            timeout_seconds=payload.get("timeout", VERIFY_DEFAULT_TIMEOUT),
            max_tokens=payload.get("max_tokens", VERIFY_DEFAULT_MAX_TOKENS),
        )
        factory = self.server.verification_provider_factory
        provider = factory() if factory is not None else build_verifier_provider("fake")
        with self.server.write_lock:
            with use_database(self.server.db_path) as connection:
                outcome = verify_claim(
                    connection,
                    payload.get("request"),
                    provider=provider,
                    limits=limits,
                )
        self._send_envelope(200, success(outcome.data, warnings=list(outcome.warnings)))

    def _post_research(self, payload: dict) -> None:
        _reject_unknown_fields(
            payload,
            frozenset(
                {
                    "question",
                    "max_papers",
                    "max_calls",
                    "max_tokens",
                    "max_seconds",
                    "k",
                    "call_timeout",
                }
            ),
        )
        limits = ResearchLimits(
            max_papers=payload.get("max_papers", DEFAULT_MAX_PAPERS),
            max_calls=payload.get("max_calls", DEFAULT_MAX_CALLS),
            max_tokens=payload.get("max_tokens", RESEARCH_DEFAULT_MAX_TOKENS),
            max_seconds=payload.get("max_seconds", DEFAULT_MAX_SECONDS),
            k=payload.get("k", DEFAULT_K),
            call_timeout_seconds=payload.get("call_timeout", DEFAULT_CALL_TIMEOUT_SECONDS),
        )
        extraction_factory = self.server.extraction_provider_factory
        verification_factory = self.server.verification_provider_factory
        extraction_provider = (
            extraction_factory() if extraction_factory is not None else build_provider("fake")
        )
        verification_provider = (
            verification_factory()
            if verification_factory is not None
            else build_verifier_provider("fake")
        )
        with self.server.write_lock:
            with use_database(self.server.db_path) as connection:
                outcome = run_research(
                    connection,
                    payload.get("question"),
                    limits=limits,
                    extraction_provider=extraction_provider,
                    verification_provider=verification_provider,
                    external=False,
                )
        self._send_envelope(
            200, success(outcome.package, warnings=list(outcome.warnings))
        )

    def _get_run(self, raw_run_id: str) -> None:
        try:
            run_id = unquote(raw_run_id, errors="strict")
        except UnicodeDecodeError:
            raise HttpError(404, "not_found", "No API route matches this path.") from None
        if (
            not run_id
            or run_id.strip() != run_id
            or run_id in {".", ".."}
            or any(character in run_id for character in ("/", "\\", "\x00"))
        ):
            raise HttpError(404, "not_found", "No API route matches this path.")
        with use_database(self.server.db_path) as connection:
            data = get_research_run(connection, run_id)
        self._send_envelope(200, success(data))

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_OPTIONS(self):
        self._handle("OPTIONS")


def create_server(
    db_path=None,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    allow_non_loopback: bool = False,
    extraction_provider_factory=None,
    verification_provider_factory=None,
) -> ArleHTTPServer:
    """Create (but do not start) the loopback ARLE HTTP server.

    The database path is explicit and resolved with the T06 rules (ARLE_DB is
    used only when db_path is None).  Each request later opens its own SQLite
    connection through use_database; the server never shares a connection
    across ThreadingHTTPServer request threads.
    """
    validated_host = _validate_host(host, allow_non_loopback)
    validated_port = _validate_port(port)
    raw_db = os.fspath(db_path) if db_path is not None else None
    resolved_db = str(resolve_database_path(raw_db))
    # Fail before binding if the DB is unusable, and apply migrations once.
    with use_database(resolved_db):
        pass
    try:
        server = ArleHTTPServer(
            (validated_host, validated_port),
            ArleRequestHandler,
            db_path=resolved_db,
            extraction_provider_factory=extraction_provider_factory,
            verification_provider_factory=verification_provider_factory,
        )
    except OSError as exc:
        raise ArleError(
            "server_bind_failed",
            "Cannot bind the ARLE HTTP server to %s:%s: %s"
            % (validated_host, validated_port, exc),
        ) from exc
    return server


__all__ = [
    "API_VERSION",
    "ArleHTTPServer",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "MAX_BODY_BYTES",
    "OPENAPI_DOCUMENT",
    "OPENAPI_VERSION",
    "create_server",
]
