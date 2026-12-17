"""Provider protocol, scripted fake providers and optional model adapters.

The extraction layer depends only on the small generate_json(prompt, schema,
limits) protocol defined here.  No provider is contacted unless a caller
explicitly selects it; tests use in-memory fakes and never open a socket.
"""
from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..errors import ArleError

# Sentinels that delimit the JSON the fake providers may read from a prompt.
# The real model prompt explains that everything between them is untrusted data.
DATA_START = "<<<ARLE_UNTRUSTED_DATA_JSON_v1>>>"
DATA_END = "<<<END_ARLE_UNTRUSTED_DATA_JSON_v1>>>"

BASE_URL_ENV_VAR = "ARLE_OPENAI_BASE_URL"
API_KEY_ENV_VAR = "ARLE_OPENAI_API_KEY"
MODEL_ENV_VAR = "ARLE_OPENAI_MODEL"

Transport = Callable[..., object]


def default_transport(request: urllib.request.Request, timeout: float):
    """The only production network call for JSON generation."""
    return urllib.request.urlopen(request, timeout=timeout)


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
    """A scripted fake generate_json provider for offline tests.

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





def _decode_prompt_data(prompt: str) -> dict:
    start = prompt.find(DATA_START)
    if start < 0:
        raise ValueError("prompt has no untrusted-data block")
    cursor = start + len(DATA_START)
    while cursor < len(prompt) and prompt[cursor].isspace():
        cursor += 1
    try:
        data, end = json.JSONDecoder().raw_decode(prompt, cursor)
    except ValueError as exc:
        raise ValueError(f"prompt untrusted-data block is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("prompt untrusted-data block must be a JSON object")
    if not prompt[end:].lstrip().startswith(DATA_END):
        raise ValueError("prompt untrusted-data block has no closing sentinel")
    return data


def _alnum_terms(text: str) -> list[str]:
    terms: list[str] = []
    current: list[str] = []
    for character in text.casefold():
        if character.isalnum():
            current.append(character)
        elif current:
            terms.append("".join(current))
            current = []
    if current:
        terms.append("".join(current))
    return terms


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|(?<=[。！？])", text.strip())
    return [part.strip() for part in parts if part.strip()]


class RuleBasedFakeProvider:
    """Deterministic offline baseline for the default extract command.

    It never calls a model or the network.  For each retrieved passage it
    quotes one sentence that overlaps the question (or the first sentence) as
    an unverified candidate.  It does not invent scope fields, units or values:
    scope is all null and fields is always empty.  The class is intentionally
    simple so the offline demo and tests stay fully reproducible.
    """

    name = "fake"

    def generate_json(
        self,
        prompt: str,
        schema: Mapping[str, object],
        limits: GenerationLimits,
    ) -> str:
        data = _decode_prompt_data(prompt)
        question = data.get("question")
        if not isinstance(question, str):
            raise ValueError("prompt data has no question")
        terms = _alnum_terms(question)
        passages = data.get("passages")
        if not isinstance(passages, list):
            raise ValueError("prompt data has no passages array")
        claims: list[dict[str, object]] = []
        for passage in passages:
            if not isinstance(passage, dict):
                continue
            text = passage.get("text")
            passage_id = passage.get("passage_id")
            if not isinstance(text, str) or not isinstance(passage_id, str):
                continue
            sentences = _split_sentences(text)
            if not sentences:
                continue
            chosen = None
            for sentence in sentences:
                folded = sentence.casefold()
                if any(term in folded for term in terms):
                    chosen = sentence
                    break
            if chosen is None:
                chosen = sentences[0]
            proposition = chosen[:4000].strip()
            if not proposition:
                continue
            claims.append(
                {
                    "claim_id": f"fake-claim-{len(claims) + 1}",
                    "kind": "author_report",
                    "proposition": proposition,
                    "scope": {
                        "model": None,
                        "dataset": None,
                        "split": None,
                        "metric": None,
                        "unit": None,
                        "budget": None,
                    },
                    "fields": [],
                    "evidence_ids": [passage_id],
                    "assessment": "unverified",
                }
            )
        return json.dumps({"claims": claims}, ensure_ascii=False)


def _close_quietly(response: object) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        close()


def _response_status(response: object) -> int:
    status = getattr(response, "status", None)
    if status is None:
        getcode = getattr(response, "getcode", None)
        if callable(getcode):
            status = getcode()
    if isinstance(status, bool) or not isinstance(status, int):
        raise ArleError(
            "provider_invalid_response",
            "OpenAI-compatible transport returned an invalid HTTP status.",
        )
    return status


class OpenAICompatibleProvider:
    """Explicit HTTPS adapter for an OpenAI-compatible chat completions endpoint.

    configure its URL and key in ARLE_OPENAI_BASE_URL and ARLE_OPENAI_API_KEY.
    It is constructed only when the caller selects the provider explicitly.
    """

    name = "openai-compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        transport: Transport | None = None,
    ) -> None:
        candidate = (base_url or "").strip()
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            raise ArleError(
                "invalid_provider_url",
                "The OpenAI-compatible base URL must be an absolute HTTPS URL.",
            )
        if parsed.username is not None or parsed.password is not None:
            raise ArleError(
                "invalid_provider_url",
                "The OpenAI-compatible base URL must not contain credentials.",
            )
        path = parsed.path.rstrip("/")
        if not path.endswith("/chat/completions"):
            path += "/chat/completions"
        self._endpoint = urllib.parse.urlunsplit(
            (parsed.scheme.lower(), parsed.netloc, path, "", "")
        )
        self._api_key = (api_key or "").strip()
        self._model = (model or "").strip()
        if not self._api_key or not self._model:
            raise ArleError(
                "provider_not_configured",
                "The OpenAI-compatible provider needs a non-empty API key and model.",
            )
        self._transport: Transport = transport if transport is not None else default_transport

    def generate_json(
        self,
        prompt: str,
        schema: Mapping[str, object],
        limits: GenerationLimits,
    ) -> str:
        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": limits.max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "arle_extraction",
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        request = urllib.request.Request(
            self._endpoint,
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            response = self._transport(request, timeout=limits.timeout_seconds)
        except urllib.error.HTTPError as exc:
            status = getattr(exc, "code", None)
            _close_quietly(exc)
            raise ArleError(
                "provider_error",
                f"OpenAI-compatible provider returned HTTP {status}.",
            ) from None
        except (TimeoutError, socket.timeout):
            raise ArleError(
                "provider_timeout",
                f"OpenAI-compatible provider timed out after "
                f"{limits.timeout_seconds} seconds.",
            ) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ArleError(
                    "provider_timeout",
                    f"OpenAI-compatible provider timed out after "
                    f"{limits.timeout_seconds} seconds.",
                ) from None
            raise ArleError(
                "provider_error",
                f"OpenAI-compatible provider request failed: {exc.reason}",
            ) from None
        except OSError as exc:
            raise ArleError(
                "provider_error", f"OpenAI-compatible provider request failed: {exc}"
            ) from None
        try:
            try:
                status = _response_status(response)
                if status != 200:
                    raise ArleError(
                        "provider_error",
                        f"OpenAI-compatible provider returned HTTP {status}.",
                    )
                try:
                    body = response.read()
                except (TimeoutError, socket.timeout):
                    raise ArleError(
                        "provider_timeout",
                        f"OpenAI-compatible provider timed out after "
                        f"{limits.timeout_seconds} seconds.",
                    ) from None
            finally:
                _close_quietly(response)
        except ArleError:
            raise
        except OSError as exc:
            raise ArleError(
                "provider_error", f"OpenAI-compatible provider read failed: {exc}"
            ) from None

        try:
            decoded = json.loads(body)
        except (TypeError, ValueError):
            raise ArleError(
                "provider_invalid_response",
                "OpenAI-compatible provider returned a non-JSON response body.",
            ) from None
        if not isinstance(decoded, dict):
            raise ArleError(
                "provider_invalid_response",
                "OpenAI-compatible provider response must be a JSON object.",
            )
        choices = decoded.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ArleError(
                "provider_invalid_response",
                "OpenAI-compatible provider response has no choices.",
            )
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise ArleError(
                "provider_invalid_response",
                "OpenAI-compatible provider response has no message content.",
            )
        return content


def _resolve_environment(
    environ: Mapping[str, str] | None,
) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def build_provider(
    name: str,
    *,
    model: str | None = None,
    environ: Mapping[str, str] | None = None,
    transport: Transport | None = None,
) -> JsonProvider:
    """Resolve a named provider without contacting any network service."""
    if name == "fake":
        return RuleBasedFakeProvider()
    if name == "openai-compatible":
        values = _resolve_environment(environ)
        base_url = (values.get(BASE_URL_ENV_VAR) or "").strip()
        api_key = (values.get(API_KEY_ENV_VAR) or "").strip()
        chosen_model = (model if model is not None else values.get(MODEL_ENV_VAR) or "").strip()
        missing: list[str] = []
        if not base_url:
            missing.append(BASE_URL_ENV_VAR)
        if not api_key:
            missing.append(API_KEY_ENV_VAR)
        if not chosen_model:
            missing.append(MODEL_ENV_VAR + " (or --model)")
        if missing:
            raise ArleError(
                "provider_not_configured",
                "Missing OpenAI-compatible configuration: " + ", ".join(missing),
            )
        return OpenAICompatibleProvider(
            base_url=base_url,
            api_key=api_key,
            model=chosen_model,
            transport=transport,
        )
    raise ArleError("invalid_provider", f"Unknown extraction provider: {name!r}")


__all__ = [
    "API_KEY_ENV_VAR",
    "BASE_URL_ENV_VAR",
    "DATA_END",
    "DATA_START",
    "FakeJsonProvider",
    "GenerationLimits",
    "JsonProvider",
    "MODEL_ENV_VAR",
    "OpenAICompatibleProvider",
    "ProviderCall",
    "RuleBasedFakeProvider",
    "build_provider",
    "default_transport",
]