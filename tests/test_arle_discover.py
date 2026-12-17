"""Offline tests for T08 OpenAlex discovery.

Every HTTP exchange in this module goes through an injected fake transport;
no test opens a socket or touches a real research catalog or note.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from arle import cli as arle_cli  # noqa: E402
from arle.errors import ArleError  # noqa: E402
from arle.providers import openalex  # noqa: E402

FIXED_NOW = datetime(2026, 12, 18, 4, 5, 6, tzinfo=timezone.utc)
RETRIEVED_AT = "2026-12-18T04:05:06Z"
CANDIDATE_FIELDS = [
    "source",
    "source_id",
    "title",
    "year",
    "doi",
    "openalex_id",
    "oa_url",
    "query",
    "retrieved_at",
]


class FakeResponse:
    """Just enough of an http.client.HTTPResponse for the provider."""

    def __init__(self, status=200, *, payload=None, body=None, headers=None):
        self.status = status
        self.headers = headers or {}
        if body is None:
            body = json.dumps(payload if payload is not None else {}).encode("utf-8")
        self._body = body
        self.closed = False

    def read(self):
        return self._body

    def close(self):
        self.closed = True


class FakeTransport:
    """A urllib-style transport: callable(request, timeout), no sockets."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.timeouts = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if len(self.responses) > 1:
            response = self.responses.pop(0)
        else:
            response = self.responses[0]
        if isinstance(response, BaseException):
            raise response
        return response


def oa_work(
    work_id,
    title,
    *,
    year=2024,
    doi=None,
    oa_url=None,
    display_name=None,
):
    """A trimmed OpenAlex /works item with extra fields left in to ignore."""
    return {
        "id": f"https://openalex.org/{work_id}",
        "display_name": title if display_name is None else display_name,
        "title": title,
        "publication_year": year,
        "doi": doi,
        "open_access": {"is_oa": bool(oa_url), "oa_url": oa_url},
        "cited_by_count": 42,
        "type": "article",
    }


def oa_payload(works, *, count=None):
    return {
        "meta": {"count": len(works) if count is None else count, "page": 1, "per_page": 20},
        "results": works,
    }



def _temporary_directory() -> Path:
    path = Path(tempfile.gettempdir()) / ("arle-t08-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def run_cli(argv):
    """Run arle.cli.main in-process and capture its UTF-8 stdout bytes."""
    buffer = io.BytesIO()
    wrapper = io.TextIOWrapper(buffer, encoding="utf-8")
    previous = sys.stdout
    try:
        sys.stdout = wrapper
        code = arle_cli.main(list(argv))
        wrapper.flush()
        raw = buffer.getvalue()
    finally:
        sys.stdout = previous
    return code, json.loads(raw.decode("utf-8")), raw


class DiscoverCliTests(unittest.TestCase):
    def test_cli_discover_returns_one_success_envelope_with_candidates(self):
        transport = FakeTransport(
            FakeResponse(
                payload=oa_payload([oa_work("W1", "Alpha Agent Memory", doi="10.1000/alpha")])
            )
        )
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, raw = run_cli(
                ["discover", "--query", " agent memory ", "--limit", "2"]
            )

        self.assertEqual(code, 0)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(payload["errors"], [])
        data = payload["data"]
        self.assertEqual(data["provider"], "openalex")
        self.assertEqual(data["query"], "agent memory")
        self.assertEqual(data["limit"], 2)
        self.assertEqual(data["filter"], None)
        self.assertEqual(data["total"], 1)
        self.assertEqual(len(data["candidates"]), 1)
        candidate = data["candidates"][0]
        self.assertEqual(list(candidate), CANDIDATE_FIELDS)
        self.assertEqual(candidate["source"], "openalex")
        self.assertEqual(candidate["source_id"], "W1")
        self.assertEqual(candidate["openalex_id"], "W1")
        self.assertEqual(candidate["doi"], "10.1000/alpha")
        self.assertEqual(candidate["query"], "agent memory")
        self.assertRegex(
            candidate["retrieved_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
        )
        self.assertEqual(raw.count(b"\n"), 1)
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[0].full_url).query
            ),
            {"search": ["agent memory"], "per_page": ["2"]},
        )

    def test_cli_discover_defaults_to_20_and_needs_no_database_configuration(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))
        env_without_db = {
            key: value for key, value in os.environ.items() if key != "ARLE_DB"
        }
        with mock.patch.dict(os.environ, env_without_db, clear=True):
            with mock.patch.object(openalex, "default_transport", transport):
                code, payload, _raw = run_cli(["discover", "--query", "agents"])

        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["limit"], 20)
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[0].full_url).query
            ),
            {"search": ["agents"], "per_page": ["20"]},
        )

    def test_cli_discover_forwards_filter_and_reports_it(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                [
                    "discover",
                    "--query",
                    "agents",
                    "--filter",
                    "publication_year:ge:2020",
                ]
            )

        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["filter"], "publication_year:ge:2020")
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[0].full_url).query
            )["filter"],
            ["publication_year:ge:2020"],
        )

    def test_cli_discover_does_not_create_a_database_or_other_files(self):
        tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        db_path = tmp / "arle.sqlite"
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))

        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                ["--db", os.fspath(db_path), "discover", "--query", "agents"]
            )

        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["total"], 0)
        self.assertFalse(db_path.exists())
        self.assertEqual(list(tmp.iterdir()), [])

    def test_cli_discover_invalid_limit_is_an_error_envelope_without_request(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                ["discover", "--query", "agents", "--limit", "0"]
            )

        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual([error["code"] for error in payload["errors"]], ["invalid_limit"])
        self.assertEqual(transport.requests, [])

    def test_cli_discover_missing_query_and_non_integer_limit_are_usage_errors(self):
        for argv in (["discover"], ["discover", "--query", "q", "--limit", "nope"]):
            with self.subTest(argv=argv):
                code, payload, _raw = run_cli(argv)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [error["code"] for error in payload["errors"]], ["usage_error"]
                )

    def test_cli_discover_provider_failure_becomes_error_envelope(self):
        transport = FakeTransport(FakeResponse(400))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(["discover", "--query", "agents"])

        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(
            [error["code"] for error in payload["errors"]], ["openalex_http_error"]
        )
        self.assertEqual(len(transport.requests), 1)

    def test_cli_help_lists_discover(self):
        help_text = arle_cli.build_parser().format_help()
        self.assertIn("discover", help_text)
        self.assertNotIn("--api-key", help_text)

    def test_cli_discover_keeps_utf8_non_ascii_titles(self):
        title = "Agent 记忆 — 检索"
        transport = FakeTransport(FakeResponse(payload=oa_payload([oa_work("W9", title)])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, raw = run_cli(["discover", "--query", "agents"])

        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["candidates"][0]["title"], title)
        self.assertIn(title.encode("utf-8"), raw)

    def test_cli_discover_reads_api_key_from_environment_without_echoing_it(self):
        secret = "cli-environment-secret-key-789"
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))
        with mock.patch.dict(os.environ, {"ARLE_OPENALEX_API_KEY": secret}):
            with mock.patch.object(openalex, "default_transport", transport):
                code, payload, raw = run_cli(["discover", "--query", "agents"])

        self.assertEqual(code, 0)
        self.assertEqual(
            transport.requests[0].get_header("Authorization"), f"Bearer {secret}"
        )
        self.assertNotIn(secret.encode("utf-8"), raw)
        self.assertNotIn(secret, transport.requests[0].full_url)


class OpenAlexDiscoveryTests(unittest.TestCase):
    def test_request_uses_get_works_search_per_page_and_ten_second_timeout(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([oa_work("W111", "Alpha")])))

        openalex.discover_works(
            "  agent memory  ",
            limit=2,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual(len(transport.requests), 1)
        request = transport.requests[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(transport.timeouts, [10.0])
        url = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(url.scheme, "https")
        self.assertEqual(url.netloc, "api.openalex.org")
        self.assertEqual(url.path, "/works")
        self.assertEqual(
            urllib.parse.parse_qs(url.query),
            {"search": ["agent memory"], "per_page": ["2"]},
        )
        self.assertIsNone(request.get_header("Authorization"))

    def test_200_response_maps_to_auditable_work_candidates(self):
        transport = FakeTransport(
            FakeResponse(
                payload=oa_payload(
                    [
                        oa_work(
                            "W111",
                            "  Alpha Agent Memory  ",
                            doi="https://doi.org/10.1000/ALPHA",
                            oa_url="https://example.invalid/alpha.pdf",
                        ),
                        oa_work("W222", "Beta Agent Memory", year=None),
                    ],
                    count=137,
                )
            )
        )

        result = openalex.discover_works(
            " agent memory ",
            limit=2,
            transport=transport,
            now=lambda: FIXED_NOW,
        )
        data = result.to_dict()

        self.assertEqual(
            data,
            {
                "provider": "openalex",
                "query": "agent memory",
                "limit": 2,
                "filter": None,
                "retrieved_at": RETRIEVED_AT,
                "total": 2,
                "upstream_total": 137,
                "candidates": [
                    {
                        "source": "openalex",
                        "source_id": "W111",
                        "title": "Alpha Agent Memory",
                        "year": 2024,
                        "doi": "10.1000/ALPHA",
                        "openalex_id": "W111",
                        "oa_url": "https://example.invalid/alpha.pdf",
                        "query": "agent memory",
                        "retrieved_at": RETRIEVED_AT,
                    },
                    {
                        "source": "openalex",
                        "source_id": "W222",
                        "title": "Beta Agent Memory",
                        "year": None,
                        "doi": None,
                        "openalex_id": "W222",
                        "oa_url": None,
                        "query": "agent memory",
                        "retrieved_at": RETRIEVED_AT,
                    },
                ],
            },
        )
        self.assertEqual(list(data["candidates"][0]), CANDIDATE_FIELDS)
        self.assertEqual(list(data["candidates"][1]), CANDIDATE_FIELDS)
        # Nothing but the /works metadata call happened: no OA URL was fetched.
        self.assertEqual(len(transport.requests), 1)

    def test_empty_results_is_a_success_with_zero_candidates(self):
        transport = FakeTransport(FakeResponse(payload={"meta": {"count": 0}, "results": []}))

        result = openalex.discover_works(
            "no such thing", transport=transport, now=lambda: FIXED_NOW
        )

        self.assertEqual(result.candidates, [])
        self.assertEqual(result.to_dict()["total"], 0)
        self.assertEqual(result.to_dict()["upstream_total"], 0)
        self.assertEqual(result.to_dict()["candidates"], [])

    def test_filter_query_parameter_is_forwarded_when_given(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))
        result = openalex.discover_works(
            "agents",
            limit=1,
            filter="publication_year:ge:2020,is_oa:true",
            transport=transport,
            now=lambda: FIXED_NOW,
        )
        query = urllib.parse.urlsplit(transport.requests[0].full_url).query
        self.assertEqual(
            urllib.parse.parse_qs(query),
            {
                "search": ["agents"],
                "per_page": ["1"],
                "filter": ["publication_year:ge:2020,is_oa:true"],
            },
        )
        self.assertEqual(
            result.to_dict()["filter"], "publication_year:ge:2020,is_oa:true"
        )

    def test_no_filter_is_sent_or_reported_when_absent(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))

        result = openalex.discover_works(
            "agents", transport=transport, now=lambda: FIXED_NOW
        )

        query = urllib.parse.urlsplit(transport.requests[0].full_url).query
        self.assertEqual(
            urllib.parse.parse_qs(query),
            {"search": ["agents"], "per_page": ["20"]},
        )
        self.assertIsNone(result.to_dict()["filter"])

    def test_invalid_query_is_rejected_before_any_transport_call(self):
        for query in ("", "  \t\n", None):
            with self.subTest(query=query):
                transport = FakeTransport(FakeResponse(payload=oa_payload([])))
                with self.assertRaises(ArleError) as caught:
                    openalex.discover_works(
                        query, transport=transport, now=lambda: FIXED_NOW
                    )
                self.assertEqual(caught.exception.code, "invalid_query")
                self.assertEqual(transport.requests, [])

    def test_invalid_limit_is_rejected_before_any_transport_call(self):
        for limit in (0, -1, 201, 1000, True, "20", 1.5, None):
            with self.subTest(limit=limit):
                transport = FakeTransport(FakeResponse(payload=oa_payload([])))
                with self.assertRaises(ArleError) as caught:
                    openalex.discover_works(
                        "agents", limit=limit, transport=transport, now=lambda: FIXED_NOW
                    )
                self.assertEqual(caught.exception.code, "invalid_limit")
                self.assertEqual(transport.requests, [])

    def test_invalid_empty_filter_is_rejected_before_any_transport_call(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))
        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "agents", filter="   ", transport=transport, now=lambda: FIXED_NOW
            )
        self.assertEqual(caught.exception.code, "invalid_filter")
        self.assertEqual(transport.requests, [])

    def test_limit_200_is_the_accepted_upper_bound(self):
        transport = FakeTransport(FakeResponse(payload=oa_payload([])))

        result = openalex.discover_works(
            "agents", limit=200, transport=transport, now=lambda: FIXED_NOW
        )

        query = urllib.parse.urlsplit(transport.requests[0].full_url).query
        self.assertEqual(urllib.parse.parse_qs(query)["per_page"], ["200"])
        self.assertEqual(result.to_dict()["limit"], 200)

    def test_candidate_dedupe_uses_canonical_doi_and_preserves_rank(self):
        works = [
            oa_work("W1", "First rank", doi="https://doi.org/10.1000/Duplicate"),
            oa_work("W2", "Second rank", doi="10.1000/duplicate"),
            oa_work("W3", "Third rank", doi="https://doi.org/10.1000/unique"),
            oa_work("W4", "Fourth rank", doi=None),
        ]
        transport = FakeTransport(FakeResponse(payload=oa_payload(works)))

        result = openalex.discover_works(
            "q", limit=4, transport=transport, now=lambda: FIXED_NOW
        )

        self.assertEqual(
            [candidate.openalex_id for candidate in result.candidates],
            ["W1", "W3", "W4"],
        )
        self.assertEqual(result.to_dict()["total"], 3)

    def test_candidate_dedupe_uses_canonical_openalex_alias(self):
        works = [
            oa_work("W7", "First", doi="10.1000/first"),
            oa_work("W7", "Duplicate id", doi="10.1000/second"),
            oa_work("W8", "Kept", doi="10.1000/third"),
        ]
        transport = FakeTransport(FakeResponse(payload=oa_payload(works)))

        result = openalex.discover_works(
            "q", limit=3, transport=transport, now=lambda: FIXED_NOW
        )

        self.assertEqual(
            [candidate.openalex_id for candidate in result.candidates],
            ["W7", "W8"],
        )

    def test_same_title_is_not_an_identity_alias(self):
        works = [
            oa_work("W1", "Same title", doi="10.1000/a"),
            oa_work("W2", "Same title", doi="10.1000/b"),
        ]
        transport = FakeTransport(FakeResponse(payload=oa_payload(works)))

        result = openalex.discover_works(
            "q", limit=2, transport=transport, now=lambda: FIXED_NOW
        )

        self.assertEqual(
            [candidate.openalex_id for candidate in result.candidates],
            ["W1", "W2"],
        )

    def test_429_then_200_retries_once_and_honours_retry_after(self):
        transport = FakeTransport(
            FakeResponse(429, headers={"Retry-After": "2"}),
            FakeResponse(200, payload=oa_payload([oa_work("W1", "Recovered")])),
        )
        sleeps = []

        result = openalex.discover_works(
            "q",
            limit=1,
            transport=transport,
            sleep=sleeps.append,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual([c.openalex_id for c in result.candidates], ["W1"])
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(sleeps, [2.0])

    def test_5xx_twice_then_200_uses_both_retries(self):
        transport = FakeTransport(
            FakeResponse(500),
            FakeResponse(503),
            FakeResponse(200, payload=oa_payload([oa_work("W1", "Recovered")])),
        )
        sleeps = []

        result = openalex.discover_works(
            "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
        )

        self.assertEqual([c.openalex_id for c in result.candidates], ["W1"])
        self.assertEqual(len(transport.requests), 3)
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(0 < delay <= 30.0 for delay in sleeps))

    def test_retries_stop_after_two_retries_and_report_http_error(self):
        transport = FakeTransport(FakeResponse(500))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
            )

        self.assertEqual(caught.exception.code, "openalex_http_error")
        self.assertEqual(len(transport.requests), 3)
        self.assertEqual(len(sleeps), 2)

    def test_retry_after_is_capped_at_thirty_seconds(self):
        transport = FakeTransport(
            FakeResponse(429, headers={"Retry-After": "9999"}),
            FakeResponse(200, payload=oa_payload([])),
        )
        sleeps = []

        openalex.discover_works(
            "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
        )

        self.assertEqual(sleeps, [30.0])
        self.assertEqual(openalex.MAX_RETRY_AFTER_SECONDS, 30.0)
        self.assertEqual(openalex.MAX_RETRIES, 2)

    def test_non_retryable_4xx_is_reported_without_retry(self):
        transport = FakeTransport(FakeResponse(400))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
            )

        self.assertEqual(caught.exception.code, "openalex_http_error")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_urllib_httperror_429_is_retried(self):
        error = urllib.error.HTTPError(
            "https://api.openalex.org/works?search=q&per_page=1",
            429,
            "Too Many Requests",
            {"Retry-After": "1"},
            None,
        )
        transport = FakeTransport(
            error,
            FakeResponse(200, payload=oa_payload([oa_work("W1", "Recovered")])),
        )
        sleeps = []

        result = openalex.discover_works(
            "q", limit=1, transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
        )

        self.assertEqual([c.openalex_id for c in result.candidates], ["W1"])
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(sleeps, [1.0])

    def test_invalid_json_is_reported_as_openalex_invalid_json(self):
        transport = FakeTransport(FakeResponse(body=b"<html>not json</html>"))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
            )

        self.assertEqual(caught.exception.code, "openalex_invalid_json")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_invalid_response_shapes_are_reported_as_invalid_response(self):
        payloads = [
            [],
            {"results": "not-a-list"},
            {"results": [{"title": "no id"}]},
            {"results": [None]},
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                transport = FakeTransport(FakeResponse(payload=payload))
                with self.assertRaises(ArleError) as caught:
                    openalex.discover_works(
                        "q", transport=transport, now=lambda: FIXED_NOW
                    )
                self.assertEqual(caught.exception.code, "openalex_invalid_response")

    def test_timeout_is_reported_without_retry(self):
        transport = FakeTransport(TimeoutError("timed out"))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
            )

        self.assertEqual(caught.exception.code, "openalex_timeout")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_urlerror_timeout_is_reported_as_timeout_without_retry(self):
        transport = FakeTransport(urllib.error.URLError(TimeoutError("timed out")))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
            )

        self.assertEqual(caught.exception.code, "openalex_timeout")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_non_timeout_urlerror_is_reported_as_unreachable_without_retry(self):
        transport = FakeTransport(urllib.error.URLError("connection refused"))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex.discover_works(
                "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
            )

        self.assertEqual(caught.exception.code, "openalex_unreachable")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_api_key_env_is_bearer_header_only_and_never_logged(self):
        secret = "super-secret-openalex-key-123"
        transport = FakeTransport(FakeResponse(200, payload=oa_payload([])))

        with self.assertLogs("arle.providers.openalex", level="DEBUG") as captured:
            openalex.discover_works(
                "q",
                transport=transport,
                environ={openalex.API_KEY_ENV_VAR: secret},
                now=lambda: FIXED_NOW,
            )

        request = transport.requests[0]
        self.assertEqual(request.get_header("Authorization"), f"Bearer {secret}")
        self.assertNotIn(secret, request.full_url)
        self.assertNotIn("api_key", urllib.parse.parse_qs(
            urllib.parse.urlsplit(request.full_url).query
        ))
        self.assertNotIn(secret, "\n".join(captured.output))

    def test_api_key_is_absent_from_error_messages_and_logs_after_retries(self):
        secret = "super-secret-openalex-key-456"
        transport = FakeTransport(FakeResponse(500))

        with self.assertLogs("arle.providers.openalex", level="DEBUG") as captured:
            with self.assertRaises(ArleError) as caught:
                openalex.discover_works(
                    "q",
                    transport=transport,
                    environ={openalex.API_KEY_ENV_VAR: secret},
                    sleep=lambda _delay: None,
                    now=lambda: FIXED_NOW,
                )

        self.assertEqual(caught.exception.code, "openalex_http_error")
        self.assertNotIn(secret, caught.exception.message)
        self.assertNotIn(secret, "\n".join(captured.output))

    def test_explicit_api_key_argument_wins_over_environment(self):
        transport = FakeTransport(FakeResponse(200, payload=oa_payload([])))

        openalex.discover_works(
            "q",
            api_key="explicit-key-xyz",
            environ={openalex.API_KEY_ENV_VAR: "environment-key-xyz"},
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual(
            transport.requests[0].get_header("Authorization"), "Bearer explicit-key-xyz"
        )

    def test_retry_after_http_date_is_parsed_against_the_clock(self):
        retry_at = format_datetime(FIXED_NOW + timedelta(seconds=7), usegmt=True)
        transport = FakeTransport(
            FakeResponse(429, headers={"Retry-After": retry_at}),
            FakeResponse(200, payload=oa_payload([])),
        )
        sleeps = []

        openalex.discover_works(
            "q", transport=transport, sleep=sleeps.append, now=lambda: FIXED_NOW
        )

        self.assertEqual(sleeps, [7.0])


if __name__ == "__main__":
    unittest.main()
