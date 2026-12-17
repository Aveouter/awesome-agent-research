"""Read-only OpenAlex Work discovery with auditable candidate metadata.

This module only calls GET https://api.openalex.org/works. It never downloads
full text and never writes to the local Work catalog or the Git repository.
HTTP access goes through an injectable transport: a callable
``transport(request, timeout=...)`` returning an HTTPResponse-like object with
``status``, ``headers`` and ``read()``. Tests inject a fake; production uses
``urllib.request.urlopen`` through :func:`default_transport`.
"""
from __future__ import annotations

import json
import logging
import math
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from ..catalog import canonical_alias
from ..errors import ArleError

PROVIDER = "openalex"
API_URL = "https://api.openalex.org/works"
DEFAULT_LIMIT = 20
MAX_LIMIT = 200
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 2
MAX_RETRY_AFTER_SECONDS = 30.0
DEFAULT_BACKOFF_SECONDS = 0.5
API_KEY_ENV_VAR = "ARLE_OPENALEX_API_KEY"
USER_AGENT = "arle-discover/0.1.0"

logger = logging.getLogger(__name__)


def default_transport(request: urllib.request.Request, timeout: float):
    """The only production network call: urllib.request.urlopen for GET."""
    return urllib.request.urlopen(request, timeout=timeout)


@dataclass(frozen=True)
class WorkCandidate:
    """One discovered candidate, carrying enough provenance to audit it."""

    source: str
    source_id: str
    title: str
    year: int | None
    doi: str | None
    openalex_id: str
    oa_url: str | None
    query: str
    retrieved_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "source": self.source,
            "source_id": self.source_id,
            "title": self.title,
            "year": self.year,
            "doi": self.doi,
            "openalex_id": self.openalex_id,
            "oa_url": self.oa_url,
            "query": self.query,
            "retrieved_at": self.retrieved_at,
        }


@dataclass(frozen=True)
class DiscoveryResult:
    """A single auditable discovery response."""

    provider: str
    query: str
    limit: int
    filter: str | None
    retrieved_at: str
    total: int
    upstream_total: int | None
    candidates: list[WorkCandidate]

    def to_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "query": self.query,
            "limit": self.limit,
            "filter": self.filter,
            "retrieved_at": self.retrieved_at,
            "total": self.total,
            "upstream_total": self.upstream_total,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
        }


Transport = Callable[..., Any]
Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _format_timestamp(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_url(query: str, limit: int, filter_value: str | None) -> str:
    params = {"search": query, "per_page": str(limit)}
    if filter_value:
        params["filter"] = filter_value
    return API_URL + "?" + urllib.parse.urlencode(params)


def _validate_query(query: object) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ArleError("invalid_query", "query must be a non-empty string")
    return query.strip()


def _validate_limit(limit: object) -> int:
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_LIMIT
    ):
        raise ArleError(
            "invalid_limit",
            f"limit must be an integer between 1 and {MAX_LIMIT}",
        )
    return limit


def _validate_filter(filter_value: object) -> str | None:
    if filter_value is None:
        return None
    if not isinstance(filter_value, str) or not filter_value.strip():
        raise ArleError("invalid_filter", "filter must be a non-empty string")
    return filter_value.strip()


def _resolve_api_key(api_key: object, environ: Mapping[str, str] | None) -> str | None:
    if api_key is None:
        values = os.environ if environ is None else environ
        api_key = values.get(API_KEY_ENV_VAR)
    if isinstance(api_key, str):
        text = api_key.strip()
        if text:
            return text
    return None


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _response_status(response: object) -> int:
    status = getattr(response, "status", None)
    if status is None:
        getcode = getattr(response, "getcode", None)
        if callable(getcode):
            status = getcode()
    if isinstance(status, bool) or not isinstance(status, int):
        raise ArleError(
            "openalex_invalid_response",
            "OpenAlex transport returned an invalid HTTP status.",
        )
    return status


def _header_value(headers: object, name: str) -> str | None:
    if headers is None:
        return None
    get = getattr(headers, "get", None)
    if callable(get):
        value = get(name)
        if value is not None:
            return value if isinstance(value, str) else str(value)
    items = getattr(headers, "items", None)
    if callable(items):
        for key, value in items():
            if isinstance(key, str) and key.casefold() == name.casefold():
                return value if isinstance(value, str) else str(value)
    return None


def _retry_after_seconds(value: str | None, moment: datetime) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
        if parsed is None:
            return None
        seconds = (_as_utc(parsed) - _as_utc(moment)).total_seconds()
    if not math.isfinite(seconds):
        return None
    return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))


def _retry_delay(attempt: int, headers: object, moment: datetime) -> float:
    parsed = _retry_after_seconds(_header_value(headers, "Retry-After"), moment)
    if parsed is not None:
        return parsed
    return min(DEFAULT_BACKOFF_SECONDS * (2**attempt), MAX_RETRY_AFTER_SECONDS)


def _is_retryable_status(status: int) -> bool:
    return status == 429 or 500 <= status <= 599


def _close_quietly(response: object) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        close()


def _decode_json(body: object) -> object:
    if isinstance(body, (bytes, bytearray, memoryview)):
        payload = bytes(body)
    elif isinstance(body, str):
        payload = body
    else:
        raise ArleError(
            "openalex_invalid_response", "OpenAlex response body is not text."
        )
    try:
        return json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        logger.warning("OpenAlex response was not valid JSON")
        raise ArleError(
            "openalex_invalid_json", "OpenAlex returned invalid JSON."
        ) from None


def _request_works(
    url: str,
    *,
    transport: Transport,
    timeout: float,
    api_key: str | None,
    sleep: Callable[[float], None],
    clock: Clock,
) -> object:
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if api_key is not None:
        headers["Authorization"] = f"Bearer {api_key}"
    attempt = 0
    while True:
        request = urllib.request.Request(url, headers=headers, method="GET")
        logger.debug(
            "OpenAlex GET %s (attempt %d of %d)",
            url,
            attempt + 1,
            MAX_RETRIES + 1,
        )
        retry_headers: object = None
        try:
            response = transport(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            retry_headers = getattr(exc, "headers", None) or getattr(exc, "hdrs", None)
            _close_quietly(exc)
        except (TimeoutError, socket.timeout):
            raise ArleError(
                "openalex_timeout",
                f"OpenAlex request timed out after {timeout} seconds.",
            ) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ArleError(
                    "openalex_timeout",
                    f"OpenAlex request timed out after {timeout} seconds.",
                ) from None
            raise ArleError(
                "openalex_unreachable",
                f"OpenAlex request failed: {exc.reason}",
            ) from None
        else:
            status = _response_status(response)
            if status == 200:
                try:
                    body = response.read()
                except (TimeoutError, socket.timeout):
                    raise ArleError(
                        "openalex_timeout",
                        f"OpenAlex request timed out after {timeout} seconds.",
                    ) from None
                finally:
                    _close_quietly(response)
                return _decode_json(body)
            retry_headers = getattr(response, "headers", None)
            _close_quietly(response)
        if _is_retryable_status(status) and attempt < MAX_RETRIES:
            delay = _retry_delay(attempt, retry_headers, clock())
            logger.warning(
                "OpenAlex HTTP %d; retrying after %.3f seconds (retry %d of %d)",
                status,
                delay,
                attempt + 1,
                MAX_RETRIES,
            )
            sleep(delay)
            attempt += 1
            continue
        raise ArleError(
            "openalex_http_error",
            f"OpenAlex request failed with HTTP {status} after {attempt + 1} attempt(s).",
        )


def _normalise_openalex_id(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("OpenAlex work is missing an id")
    token = raw.strip().rstrip("/").rsplit("/", 1)[-1]
    if len(token) > 1 and token[0] in "Ww" and token[1:].isdigit():
        return "W" + token[1:]
    raise ValueError(f"unexpected OpenAlex id: {raw!r}")


def _normalise_doi(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    lowered = text.casefold()
    for prefix in (
        "https://doi.org/",
        "http://doi.org/",
        "https://dx.doi.org/",
        "http://dx.doi.org/",
        "doi:",
    ):
        if lowered.startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    return text or None


def _oa_url(work: dict[str, Any]) -> str | None:
    open_access = work.get("open_access")
    if isinstance(open_access, dict):
        value = open_access.get("oa_url")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _candidate_from_work(
    work: object, *, query: str, retrieved_at: str
) -> WorkCandidate:
    if not isinstance(work, dict):
        raise ValueError("OpenAlex result is not an object")
    openalex_id = _normalise_openalex_id(work.get("id"))
    title_value = work.get("title")
    if not isinstance(title_value, str) or not title_value.strip():
        title_value = work.get("display_name")
    title = title_value.strip() if isinstance(title_value, str) else ""
    year = work.get("publication_year")
    if isinstance(year, bool) or not isinstance(year, int):
        year = None
    return WorkCandidate(
        source=PROVIDER,
        source_id=openalex_id,
        title=title,
        year=year,
        doi=_normalise_doi(work.get("doi")),
        openalex_id=openalex_id,
        oa_url=_oa_url(work),
        query=query,
        retrieved_at=retrieved_at,
    )


def _candidate_alias_keys(candidate: WorkCandidate) -> list[str]:
    keys = [canonical_alias("openalex:" + candidate.openalex_id)]
    if candidate.doi:
        keys.append(canonical_alias("doi:" + candidate.doi))
    return keys


def _dedupe_candidates(candidates: list[WorkCandidate]) -> list[WorkCandidate]:
    """Drop later candidates sharing a canonical alias; keep first-seen rank."""
    seen: set[str] = set()
    kept: list[WorkCandidate] = []
    for candidate in candidates:
        keys = _candidate_alias_keys(candidate)
        if any(key in seen for key in keys):
            continue
        seen.update(keys)
        kept.append(candidate)
    return kept


def discover_works(
    query: str,
    *,
    limit: int = DEFAULT_LIMIT,
    filter: str | None = None,
    api_key: str | None = None,
    environ: Mapping[str, str] | None = None,
    transport: Transport | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    sleep: Callable[[float], None] | None = None,
    now: Clock | None = None,
) -> DiscoveryResult:
    """Discover OpenAlex works and return candidates without registering them."""
    query_text = _validate_query(query)
    validated_limit = _validate_limit(limit)
    filter_text = _validate_filter(filter)
    transport = transport or default_transport
    sleep_fn = time.sleep if sleep is None else sleep
    clock = now or _utcnow
    resolved_key = _resolve_api_key(api_key, environ)
    url = _build_url(query_text, validated_limit, filter_text)
    payload = _request_works(
        url,
        transport=transport,
        timeout=timeout,
        api_key=resolved_key,
        sleep=sleep_fn,
        clock=clock,
    )
    retrieved_at = _format_timestamp(clock())
    if not isinstance(payload, dict):
        raise ArleError(
            "openalex_invalid_response",
            "OpenAlex response must be a JSON object.",
        )
    results = payload.get("results")
    if not isinstance(results, list):
        raise ArleError(
            "openalex_invalid_response",
            "OpenAlex response has no results list.",
        )
    candidates: list[WorkCandidate] = []
    for work in results:
        try:
            candidates.append(
                _candidate_from_work(
                    work, query=query_text, retrieved_at=retrieved_at
                )
            )
        except ValueError as exc:
            raise ArleError("openalex_invalid_response", str(exc)) from None
    candidates = _dedupe_candidates(candidates)
    meta = payload.get("meta")
    upstream_total = meta.get("count") if isinstance(meta, dict) else None
    if isinstance(upstream_total, bool) or not isinstance(upstream_total, int):
        upstream_total = None
    return DiscoveryResult(
        provider=PROVIDER,
        query=query_text,
        limit=validated_limit,
        filter=filter_text,
        retrieved_at=retrieved_at,
        total=len(candidates),
        upstream_total=upstream_total,
        candidates=candidates,
    )
