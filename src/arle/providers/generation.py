"""Provider protocol, scripted fake providers and optional model adapters.

The extraction layer depends only on the small `generate_json(prompt, schema,
limits)` protocol defined here.  No provider is contacted unless a caller
explicitly selects it; tests use in-memory fakes and never open a socket.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..errors import ArleError

# Sentinels that delimit the JSON the fake providers may read from a prompt.
# The real model prompt explains that everything between them is untrusted data.
DATA_START = "<<<ARLE_UNTRUSTED_DATA_JSON_v1>>>"
DATA_END = "<<<END_ARLE_UNTRUSTED_DATA_JSON_v1>>>"


@dataclass(frozen=True)
class GenerationLimits:
    """Per-call limits passed to every provider implementation."""

    max_tokens: int
    timeout_seconds: float
    max_calls: int


@dataclass(frozen=True)
class ProviderCall:
    """What a fake provider observed, for assertions and audit."""

    prompt: str
    schema: Mapping[str, object]
    limits: GenerationLimits


@runtime_checkable
class JsonProvider(Protocol):
    """The replaceable model seam used by structural extraction."""

    name: str

    def generate_json(
        self,
        prompt: str,
        schema: Mapping[str, object],
        limits: GenerationLimits,
    ) -> str: ...


class FakeJsonProvider:
    """A scripted fake `generate_json` provider for offline tests.

    Each response may be a JSON string (returned verbatim), a JSON-compatible
    object (serialized for the caller), or an exception instance (raised).
    """

    name = "fake"

    def __init__(self, responses: Sequence[object]) -> None:
        self._responses = list(responses)
        self._index = 0
        self.calls: list[ProviderCall] = []

    def generate_json(
        self,
        prompt: str,
        schema: Mapping[str, object],
        limits: GenerationLimits,
    ) -> str:
        self.calls.append(ProviderCall(prompt=prompt, schema=schema, limits=limits))
        if self._index >= len(self._responses):
            raise AssertionError("FakeJsonProvider has no scripted response left")
        response = self._responses[self._index]
        self._index += 1
        if isinstance(response, BaseException):
            raise response
        if isinstance(response, str):
            return response
        return json.dumps(response, ensure_ascii=False)


def build_provider(
    name: str,
    *,
    model: str | None = None,
    environ: Mapping[str, str] | None = None,
    transport: object | None = None,
) -> JsonProvider:
    """Resolve a named provider.  Network adapters are added separately."""
    raise ArleError("invalid_provider", f"Unknown extraction provider: {name!r}")


__all__ = [
    "DATA_END",
    "DATA_START",
    "FakeJsonProvider",
    "GenerationLimits",
    "JsonProvider",
    "ProviderCall",
    "build_provider",
]
