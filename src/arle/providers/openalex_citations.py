"""Read-only OpenAlex citation neighborhood (depth 1) with auditable edges.

The provider reads one hop only: a Work's `referenced_works` for forward
relation and `/works?filter=cites:W...` for backward relation. HTTP access
reuses the injectable transport, retry and timeout behaviour of
`arle.providers.openalex`; tests inject a fake transport and never open a
socket or touch the local catalog.
"""
from __future__ import annotations

import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..catalog import canonical_alias
from ..errors import ArleError
from . import openalex

PROVIDER = "openalex"
RELATION = "cites"
API_URL = openalex.API_URL
DEFAULT_DIRECTION = "both"
DIRECTIONS = ("forward", "backward", "both")
DEPTH = 1
DEFAULT_LIMIT = 10
MAX_LIMIT = 1000
MAX_PER_PAGE = 200
MAX_PAGES = 100

_OPENALEX_HOSTS = frozenset({"openalex.org", "www.openalex.org", "api.openalex.org"})

Transport = Callable[..., Any]
Clock = Callable[[], datetime]


@dataclass(frozen=True)
class CitationEdge:
    """One sourced citation relation: `from` cites `to`."""

    from_work_external_id: str
    to_work_external_id: str
    relation: str
    provider: str
    retrieved_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "from_work_external_id": self.from_work_external_id,
            "to_work_external_id": self.to_work_external_id,
            "relation": self.relation,
            "provider": self.provider,
            "retrieved_at": self.retrieved_at,
        }


@dataclass(frozen=True)
class CitationNeighborsResult:
    """One depth-1 citation neighborhood response with shared provenance."""

    provider: str
    openalex_id: str
    direction: str
    depth: int
    limit: int
    retrieved_at: str
    total: int
    truncated: bool
    edges: list[CitationEdge]

    def to_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "openalex_id": self.openalex_id,
            "direction": self.direction,
            "depth": self.depth,
            "limit": self.limit,
            "retrieved_at": self.retrieved_at,
            "total": self.total,
            "truncated": self.truncated,
            "edges": [edge.to_dict() for edge in self.edges],
        }


def normalize_openalex_id(raw: object) -> str:
    """Return the short `W...` id for a supported OpenAlex alias form."""
    if not isinstance(raw, str) or not raw.strip():
        raise ArleError(
            "invalid_openalex_id",
            "openalex_id must be a non-empty OpenAlex work id, e.g. W2741809807.",
        )
    text = raw.strip()
    if "://" in text:
        parts = urllib.parse.urlsplit(text)
        if (parts.hostname or "").casefold() not in _OPENALEX_HOSTS:
            raise ArleError(
                "invalid_openalex_id",
                f"openalex_id must name an openalex.org work: {raw!r}",
            )
        token = parts.path.rstrip("/").rsplit("/", 1)[-1]
    else:
        if text.casefold().startswith("openalex:"):
            text = text[len("openalex:") :]
        token = text.strip().strip("/")
    try:
        return openalex._normalise_openalex_id(token)
    except ValueError:
        raise ArleError(
            "invalid_openalex_id",
            f"openalex_id must be an OpenAlex work id like W2741809807: {raw!r}",
        ) from None


def _validate_direction(direction: object) -> str:
    if not isinstance(direction, str):
        raise ArleError(
            "invalid_direction", "direction must be one of: forward, backward, both"
        )
    text = direction.strip().casefold()
    if text not in DIRECTIONS:
        raise ArleError(
            "invalid_direction", "direction must be one of: forward, backward, both"
        )
    return text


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


def _validate_depth(depth: object) -> int:
    if isinstance(depth, bool) or not isinstance(depth, int) or depth != DEPTH:
        raise ArleError("invalid_depth", "depth must be 1; only direct neighbors are supported")
    return depth


def _response_id(raw: object) -> str:
    try:
        return openalex._normalise_openalex_id(raw)
    except ValueError as exc:
        raise ArleError("openalex_invalid_response", str(exc)) from None


def _edge_key(from_id: str, to_id: str) -> tuple[str, str]:
    return (
        canonical_alias("openalex:" + from_id),
        canonical_alias("openalex:" + to_id),
    )


def _forward_ids(
    seed: str, *, request: Callable[[str], object], limit: int
) -> tuple[list[str], bool]:
    payload = request(API_URL + "/" + seed)
    if not isinstance(payload, dict):
        raise ArleError(
            "openalex_invalid_response",
            "OpenAlex work response must be a JSON object.",
        )
    references = payload.get("referenced_works")
    if not isinstance(references, list):
        raise ArleError(
            "openalex_invalid_response",
            "OpenAlex work response has no referenced_works list.",
        )
    seen: set[tuple[str, str]] = set()
    ids: list[str] = []
    for raw in references:
        reference_id = _response_id(raw)
        key = _edge_key(seed, reference_id)
        if key in seen:
            continue
        seen.add(key)
        ids.append(reference_id)
    truncated = len(ids) > limit
    return ids[:limit], truncated


def citation_neighbors(
    openalex_id: object,
    *,
    direction: object = DEFAULT_DIRECTION,
    limit: object = DEFAULT_LIMIT,
    depth: object = DEPTH,
    api_key: str | None = None,
    environ: Mapping[str, str] | None = None,
    transport: Transport | None = None,
    timeout: float = openalex.DEFAULT_TIMEOUT_SECONDS,
    sleep: Callable[[float], None] | None = None,
    now: Clock | None = None,
) -> CitationNeighborsResult:
    """Return one-hop citations around an OpenAlex work as sourced edges."""
    seed = normalize_openalex_id(openalex_id)
    direction_text = _validate_direction(direction)
    validated_limit = _validate_limit(limit)
    validated_depth = _validate_depth(depth)
    if direction_text != "forward":
        raise ArleError(
            "invalid_direction", "only forward is implemented in this slice"
        )
    resolved_transport = transport or openalex.default_transport
    sleep_fn = time.sleep if sleep is None else sleep
    clock = now or openalex._utcnow
    resolved_key = openalex._resolve_api_key(api_key, environ)

    def request(url: str) -> object:
        return openalex._request_works(
            url,
            transport=resolved_transport,
            timeout=timeout,
            api_key=resolved_key,
            sleep=sleep_fn,
            clock=clock,
        )

    referenced_ids, truncated = _forward_ids(seed, request=request, limit=validated_limit)
    retrieved_at = openalex._format_timestamp(clock())
    edges = [
        CitationEdge(
            from_work_external_id=seed,
            to_work_external_id=reference_id,
            relation=RELATION,
            provider=PROVIDER,
            retrieved_at=retrieved_at,
        )
        for reference_id in referenced_ids
    ]
    return CitationNeighborsResult(
        provider=PROVIDER,
        openalex_id=seed,
        direction=direction_text,
        depth=validated_depth,
        limit=validated_limit,
        retrieved_at=retrieved_at,
        total=len(edges),
        truncated=truncated,
        edges=edges,
    )
