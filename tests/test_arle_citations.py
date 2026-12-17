"""Offline tests for T13 OpenAlex citation-neighborhood (depth 1) edges.

Every HTTP exchange in this module goes through an injected fake transport;
no test opens a socket or touches a real research catalog, note or database.
"""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from arle import cli as arle_cli  # noqa: E402
from arle.errors import ArleError  # noqa: E402
from arle.providers import openalex, openalex_citations  # noqa: E402

FIXED_NOW = datetime(2026, 12, 18, 4, 5, 6, tzinfo=timezone.utc)
RETRIEVED_AT = "2026-12-18T04:05:06Z"
EDGE_FIELDS = [
    "from_work_external_id",
    "to_work_external_id",
    "relation",
    "provider",
    "retrieved_at",
]
DATA_FIELDS = [
    "provider",
    "openalex_id",
    "direction",
    "depth",
    "limit",
    "retrieved_at",
    "total",
    "truncated",
    "edges",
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


def work_payload(work_id, referenced_works):
    """A trimmed OpenAlex single-work response with extra fields ignored."""
    return {
        "id": f"https://openalex.org/{work_id}",
        "display_name": f"Seed {work_id}",
        "referenced_works": referenced_works,
        "referenced_works_count": len(referenced_works),
        "cited_by_count": 3,
    }


def citing_work(work_id):
    """A trimmed OpenAlex /works result as returned by filter=cites."""
    return {
        "id": f"https://openalex.org/{work_id}",
        "display_name": f"Citing {work_id}",
        "publication_year": 2024,
    }


def citing_works(start, count):
    return [citing_work(f"W{start + index}") for index in range(count)]


def reverse_payload(works, *, count=None):
    return {
        "meta": {
            "count": len(works) if count is None else count,
            "page": 1,
            "per_page": 200,
        },
        "results": works,
    }


def edge(from_id, to_id):
    return {
        "from_work_external_id": from_id,
        "to_work_external_id": to_id,
        "relation": "cites",
        "provider": "openalex",
        "retrieved_at": RETRIEVED_AT,
    }


class CitationForwardTests(unittest.TestCase):
    def test_forward_request_gets_work_and_maps_referenced_works_to_cites_edges(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    [
                        "https://openalex.org/W201",
                        "https://openalex.org/W202",
                    ],
                )
            )
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="forward",
            limit=10,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual(
            result.to_dict(),
            {
                "provider": "openalex",
                "openalex_id": "W100",
                "direction": "forward",
                "depth": 1,
                "limit": 10,
                "retrieved_at": RETRIEVED_AT,
                "total": 2,
                "truncated": False,
                "edges": [
                    edge("W100", "W201"),
                    edge("W100", "W202"),
                ],
            },
        )
        data = result.to_dict()
        self.assertEqual(list(data), DATA_FIELDS)
        for item in data["edges"]:
            self.assertEqual(list(item), EDGE_FIELDS)
        self.assertEqual(len(transport.requests), 1)
        request = transport.requests[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(transport.timeouts, [10.0])
        self.assertEqual(
            request.full_url, "https://api.openalex.org/works/W100"
        )
        self.assertIsNone(request.get_header("Authorization"))

    def test_forward_accepts_empty_referenced_works_as_zero_edges(self):
        transport = FakeTransport(
            FakeResponse(payload=work_payload("W100", []))
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="forward",
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["edges"], [])
        self.assertEqual(data["total"], 0)
        self.assertFalse(data["truncated"])
        self.assertEqual(data["depth"], 1)

    def test_forward_normalizes_referenced_work_alias_urls_to_short_ids(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    [
                        "https://openalex.org/W201",
                        "https://openalex.org/w202/",
                        "W203",
                    ],
                )
            )
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="forward",
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual(
            [item["to_work_external_id"] for item in result.to_dict()["edges"]],
            ["W201", "W202", "W203"],
        )


class CitationBackwardAndBothTests(unittest.TestCase):
    def test_backward_request_filters_cites_and_maps_citing_works_to_seed_edges(self):
        transport = FakeTransport(
            FakeResponse(
                payload=reverse_payload(
                    [citing_work("W301"), citing_work("W302")], count=2
                )
            )
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=10,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual(
            result.to_dict(),
            {
                "provider": "openalex",
                "openalex_id": "W100",
                "direction": "backward",
                "depth": 1,
                "limit": 10,
                "retrieved_at": RETRIEVED_AT,
                "total": 2,
                "truncated": False,
                "edges": [
                    edge("W301", "W100"),
                    edge("W302", "W100"),
                ],
            },
        )
        self.assertEqual(len(transport.requests), 1)
        request = transport.requests[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(transport.timeouts, [10.0])
        parts = urllib.parse.urlsplit(request.full_url)
        self.assertEqual(parts.path, "/works")
        self.assertEqual(
            urllib.parse.parse_qs(parts.query),
            {
                "filter": ["cites:W100"],
                "per_page": ["10"],
                "page": ["1"],
            },
        )

    def test_both_direction_round_robin_interleaves_forward_then_backward(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    [
                        "https://openalex.org/W201",
                        "https://openalex.org/W202",
                        "https://openalex.org/W203",
                    ],
                )
            ),
            FakeResponse(
                payload=reverse_payload(
                    [citing_work("W301"), citing_work("W302"), citing_work("W303")],
                    count=3,
                )
            ),
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="both",
            limit=10,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual((data["direction"], data["total"], data["truncated"]), ("both", 6, False))
        self.assertEqual(
            [
                (item["from_work_external_id"], item["to_work_external_id"])
                for item in data["edges"]
            ],
            [
                ("W100", "W201"),
                ("W301", "W100"),
                ("W100", "W202"),
                ("W302", "W100"),
                ("W100", "W203"),
                ("W303", "W100"),
            ],
        )
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(
            urllib.parse.urlsplit(transport.requests[0].full_url).path,
            "/works/W100",
        )
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[1].full_url).query
            )["filter"],
            ["cites:W100"],
        )

    def test_both_direction_shares_one_global_limit_with_round_robin_fairness(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    [
                        "https://openalex.org/W201",
                        "https://openalex.org/W202",
                        "https://openalex.org/W203",
                        "https://openalex.org/W204",
                    ],
                )
            ),
            FakeResponse(
                payload=reverse_payload(
                    [
                        citing_work("W301"),
                        citing_work("W302"),
                        citing_work("W303"),
                        citing_work("W304"),
                    ],
                    count=4,
                )
            ),
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="both",
            limit=3,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 3)
        self.assertTrue(data["truncated"])
        self.assertEqual(
            [
                (item["from_work_external_id"], item["to_work_external_id"])
                for item in data["edges"]
            ],
            [
                ("W100", "W201"),
                ("W301", "W100"),
                ("W100", "W202"),
            ],
        )
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[1].full_url).query
            ),
            {
                "filter": ["cites:W100"],
                "per_page": ["3"],
                "page": ["1"],
            },
        )

    def test_default_direction_is_both_with_limit_10_and_depth_1(self):
        transport = FakeTransport(
            FakeResponse(payload=work_payload("W100", [])),
            FakeResponse(payload=reverse_payload([])),
        )

        result = openalex_citations.citation_neighbors(
            "W100", transport=transport, now=lambda: FIXED_NOW
        )

        data = result.to_dict()
        self.assertEqual(data["direction"], "both")
        self.assertEqual(data["limit"], 10)
        self.assertEqual(data["depth"], 1)
        self.assertTrue(data["truncated"] is False)
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[1].full_url).query
            )["per_page"],
            ["10"],
        )

    def test_forward_duplicate_reference_aliases_keep_the_first_edge_only(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    [
                        "https://openalex.org/W201",
                        "W201",
                        "https://openalex.org/w201/",
                        "https://openalex.org/W202",
                    ],
                )
            )
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="forward",
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(
            [item["to_work_external_id"] for item in data["edges"]],
            ["W201", "W202"],
        )
        self.assertEqual(data["total"], 2)

    def test_both_direction_dedupes_a_self_citation_seen_in_both_streams(self):
        transport = FakeTransport(
            FakeResponse(payload=work_payload("W100", ["https://openalex.org/W100"])),
            FakeResponse(payload=reverse_payload([citing_work("W100")], count=1)),
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="both",
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["edges"], [edge("W100", "W100")])
        self.assertEqual(data["total"], 1)

    def test_forward_limit_truncates_and_reports_truncation(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    [
                        "https://openalex.org/W201",
                        "https://openalex.org/W202",
                        "https://openalex.org/W203",
                    ],
                )
            )
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="forward",
            limit=2,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["truncated"])
        self.assertEqual(
            [item["to_work_external_id"] for item in data["edges"]],
            ["W201", "W202"],
        )

    def test_forward_limit_equal_to_all_references_is_not_truncated(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100",
                    ["https://openalex.org/W201", "https://openalex.org/W202"],
                )
            )
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="forward",
            limit=2,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 2)
        self.assertFalse(data["truncated"])


class CitationPaginationTests(unittest.TestCase):
    def test_backward_paginates_when_limit_exceeds_one_page(self):
        transport = FakeTransport(
            FakeResponse(payload=reverse_payload(citing_works(1001, 200), count=300)),
            FakeResponse(payload=reverse_payload(citing_works(1201, 200), count=300)),
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=250,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 250)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["edges"][0]["from_work_external_id"], "W1001")
        self.assertEqual(data["edges"][199]["from_work_external_id"], "W1200")
        self.assertEqual(data["edges"][200]["from_work_external_id"], "W1201")
        self.assertEqual(data["edges"][-1]["from_work_external_id"], "W1250")
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[0].full_url).query
            ),
            {"filter": ["cites:W100"], "per_page": ["200"], "page": ["1"]},
        )
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[1].full_url).query
            ),
            {"filter": ["cites:W100"], "per_page": ["200"], "page": ["2"]},
        )

    def test_backward_stops_at_upstream_count_without_requesting_another_page(self):
        transport = FakeTransport(
            FakeResponse(payload=reverse_payload(citing_works(1001, 200), count=250)),
            FakeResponse(payload=reverse_payload(citing_works(1201, 50), count=250)),
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=250,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 250)
        self.assertFalse(data["truncated"])
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(data["edges"][-1]["from_work_external_id"], "W1250")

    def test_backward_stops_on_a_short_page_when_meta_is_missing(self):
        transport = FakeTransport(
            FakeResponse(payload={"results": citing_works(1001, 2)})
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=250,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 2)
        self.assertFalse(data["truncated"])
        self.assertEqual(len(transport.requests), 1)

    def test_backward_dedupes_a_citing_work_repeated_across_pages(self):
        transport = FakeTransport(
            FakeResponse(
                payload=reverse_payload(
                    [citing_work("W301"), citing_work("W301")], count=4
                )
            ),
            FakeResponse(
                payload=reverse_payload(
                    [citing_work("W301"), citing_work("W302")], count=4
                )
            ),
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=2,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 2)
        self.assertFalse(data["truncated"])
        self.assertEqual(
            [item["from_work_external_id"] for item in data["edges"]],
            ["W301", "W302"],
        )
        self.assertEqual(len(transport.requests), 2)

    def test_max_limit_uses_the_200_per_page_cap(self):
        transport = FakeTransport(
            FakeResponse(payload=reverse_payload(citing_works(1001, 200), count=200))
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=openalex_citations.MAX_LIMIT,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["limit"], 1000)
        self.assertEqual(data["total"], 200)
        self.assertFalse(data["truncated"])
        self.assertEqual(
            urllib.parse.parse_qs(
                urllib.parse.urlsplit(transport.requests[0].full_url).query
            )["per_page"],
            ["200"],
        )

    def test_full_page_without_meta_count_is_conservatively_truncated(self):
        transport = FakeTransport(
            FakeResponse(payload={"results": citing_works(1001, 2)})
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=2,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["truncated"])

    def test_page_safety_cap_stops_an_endless_duplicate_stream(self):
        duplicates = [citing_work("W301")] * 200
        transport = FakeTransport(
            FakeResponse(payload=reverse_payload(duplicates, count=10**6))
        )

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            limit=openalex_citations.MAX_LIMIT,
            transport=transport,
            now=lambda: FIXED_NOW,
        )

        data = result.to_dict()
        self.assertEqual(data["total"], 1)
        self.assertTrue(data["truncated"])
        self.assertEqual(len(transport.requests), openalex_citations.MAX_PAGES)


class CitationRetryTests(unittest.TestCase):
    def test_backward_429_retries_with_retry_after_then_succeeds(self):
        transport = FakeTransport(
            FakeResponse(429, headers={"Retry-After": "2"}),
            FakeResponse(payload=reverse_payload([citing_work("W301")], count=1)),
        )
        sleeps = []

        result = openalex_citations.citation_neighbors(
            "W100",
            direction="backward",
            transport=transport,
            sleep=sleeps.append,
            now=lambda: FIXED_NOW,
        )

        self.assertEqual(
            [item["from_work_external_id"] for item in result.to_dict()["edges"]],
            ["W301"],
        )
        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(sleeps, [2.0])

    def test_repeated_429_ends_as_openalex_http_error_after_two_retries(self):
        transport = FakeTransport(FakeResponse(429, headers={"Retry-After": "1"}))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex_citations.citation_neighbors(
                "W100",
                direction="forward",
                transport=transport,
                sleep=sleeps.append,
                now=lambda: FIXED_NOW,
            )

        self.assertEqual(caught.exception.code, "openalex_http_error")
        self.assertEqual(len(transport.requests), 3)
        self.assertEqual(len(sleeps), 2)

    def test_timeout_is_reported_as_openalex_timeout_without_retry(self):
        transport = FakeTransport(TimeoutError("timed out"))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex_citations.citation_neighbors(
                "W100",
                direction="forward",
                transport=transport,
                sleep=sleeps.append,
                now=lambda: FIXED_NOW,
            )

        self.assertEqual(caught.exception.code, "openalex_timeout")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_invalid_json_is_reported_as_openalex_invalid_json(self):
        transport = FakeTransport(FakeResponse(body=b"<html>not json</html>"))

        with self.assertRaises(ArleError) as caught:
            openalex_citations.citation_neighbors(
                "W100",
                direction="forward",
                transport=transport,
                now=lambda: FIXED_NOW,
            )

        self.assertEqual(caught.exception.code, "openalex_invalid_json")
        self.assertEqual(len(transport.requests), 1)

    def test_non_retryable_404_is_reported_without_retry(self):
        transport = FakeTransport(FakeResponse(404))
        sleeps = []

        with self.assertRaises(ArleError) as caught:
            openalex_citations.citation_neighbors(
                "W100",
                direction="forward",
                transport=transport,
                sleep=sleeps.append,
                now=lambda: FIXED_NOW,
            )

        self.assertEqual(caught.exception.code, "openalex_http_error")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(sleeps, [])

    def test_api_key_env_is_a_bearer_header_only_and_never_logged(self):
        secret = "super-secret-citations-key-123"
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))

        with self.assertLogs("arle.providers.openalex", level="DEBUG") as captured:
            openalex_citations.citation_neighbors(
                "W100",
                direction="forward",
                transport=transport,
                environ={openalex.API_KEY_ENV_VAR: secret},
                now=lambda: FIXED_NOW,
            )

        request = transport.requests[0]
        self.assertEqual(request.get_header("Authorization"), f"Bearer {secret}")
        self.assertNotIn(secret, request.full_url)
        self.assertNotIn(secret, "\n".join(captured.output))


class CitationValidationTests(unittest.TestCase):
    def _assert_code(self, code, **kwargs):
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        with self.assertRaises(ArleError) as caught:
            openalex_citations.citation_neighbors(
                transport=transport, now=lambda: FIXED_NOW, **kwargs
            )
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(transport.requests, [])

    def test_invalid_direction_is_rejected_before_any_transport_call(self):
        for direction in ("sideways", "", None, 3, "both;forward"):
            with self.subTest(direction=direction):
                self._assert_code("invalid_direction", openalex_id="W100", direction=direction)

    def test_invalid_limit_is_rejected_before_any_transport_call(self):
        for limit in (0, -1, 1001, True, 1.5, "10", None):
            with self.subTest(limit=limit):
                self._assert_code("invalid_limit", openalex_id="W100", limit=limit)

    def test_invalid_depth_is_rejected_before_any_transport_call(self):
        for depth in (0, 2, True, "1", None):
            with self.subTest(depth=depth):
                self._assert_code("invalid_depth", openalex_id="W100", depth=depth)

    def test_invalid_openalex_id_is_rejected_before_any_transport_call(self):
        for raw in (
            "",
            "   ",
            None,
            3,
            "Wabc",
            "https://example.org/W1",
            "doi:10.1000/x",
            "W100/W200",
            "W-1",
        ):
            with self.subTest(raw=raw):
                self._assert_code("invalid_openalex_id", openalex_id=raw, direction="forward")

    def test_seed_alias_forms_normalize_to_the_same_short_openalex_id(self):
        for raw in (
            "W100",
            "w100",
            "W100/",
            "openalex:W100",
            "https://openalex.org/W100",
            "https://openalex.org/W100/",
            "https://api.openalex.org/works/W100",
        ):
            with self.subTest(raw=raw):
                transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
                result = openalex_citations.citation_neighbors(
                    raw,
                    direction="forward",
                    transport=transport,
                    now=lambda: FIXED_NOW,
                )
                self.assertEqual(result.to_dict()["openalex_id"], "W100")
                self.assertEqual(
                    transport.requests[0].full_url,
                    "https://api.openalex.org/works/W100",
                )

    def test_malformed_openalex_url_is_an_invalid_id_error_not_internal_error(self):
        self._assert_code(
            "invalid_openalex_id",
            openalex_id="https://[not-an-ipv6/W100",
            direction="forward",
        )

    def test_direction_is_trimmed_casefolded_and_host_case_is_ignored(self):
        transport = FakeTransport(
            FakeResponse(payload=work_payload("W100", [])),
            FakeResponse(payload=reverse_payload([])),
        )
        result = openalex_citations.citation_neighbors(
            "HTTPS://OpenAlex.org/W100",
            direction="  BOTH  ",
            transport=transport,
            now=lambda: FIXED_NOW,
        )
        self.assertEqual(result.to_dict()["direction"], "both")
        self.assertEqual(result.to_dict()["openalex_id"], "W100")
        self.assertEqual(len(transport.requests), 2)

    def test_invalid_referenced_works_shape_is_an_invalid_response(self):
        payloads = [
            {"id": "https://openalex.org/W100"},
            {"id": "https://openalex.org/W100", "referenced_works": "nope"},
            {"id": "https://openalex.org/W100", "referenced_works": [None]},
            {"id": "https://openalex.org/W100", "referenced_works": ["not-an-id"]},
            [],
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                transport = FakeTransport(FakeResponse(payload=payload))
                with self.assertRaises(ArleError) as caught:
                    openalex_citations.citation_neighbors(
                        "W100",
                        direction="forward",
                        transport=transport,
                        now=lambda: FIXED_NOW,
                    )
                self.assertEqual(caught.exception.code, "openalex_invalid_response")

    def test_invalid_backward_response_shape_is_an_invalid_response(self):
        payloads = [
            {"results": "not-a-list"},
            {"results": [None]},
            {"results": [{"display_name": "no id"}]},
            [],
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                transport = FakeTransport(FakeResponse(payload=payload))
                with self.assertRaises(ArleError) as caught:
                    openalex_citations.citation_neighbors(
                        "W100",
                        direction="backward",
                        transport=transport,
                        now=lambda: FIXED_NOW,
                    )
                self.assertEqual(caught.exception.code, "openalex_invalid_response")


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


class CitationCliTests(unittest.TestCase):
    def test_cli_citation_neighbors_returns_one_success_envelope_with_edges(self):
        transport = FakeTransport(
            FakeResponse(
                payload=work_payload(
                    "W100", ["https://openalex.org/W201", "https://openalex.org/W202"]
                )
            )
        )
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, raw = run_cli(
                [
                    "citation-neighbors",
                    "--openalex-id",
                    "W100",
                    "--direction",
                    "forward",
                    "--limit",
                    "2",
                ]
            )

        self.assertEqual(code, 0)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(payload["errors"], [])
        data = payload["data"]
        self.assertEqual(list(data), DATA_FIELDS)
        self.assertEqual(data["provider"], "openalex")
        self.assertEqual(data["openalex_id"], "W100")
        self.assertEqual(data["direction"], "forward")
        self.assertEqual(data["depth"], 1)
        self.assertEqual(data["limit"], 2)
        self.assertEqual(data["total"], 2)
        self.assertFalse(data["truncated"])
        self.assertEqual(
            [
                (
                    item["from_work_external_id"],
                    item["to_work_external_id"],
                    item["relation"],
                    item["provider"],
                )
                for item in data["edges"]
            ],
            [
                ("W100", "W201", "cites", "openalex"),
                ("W100", "W202", "cites", "openalex"),
            ],
        )
        self.assertRegex(data["retrieved_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        for item in data["edges"]:
            self.assertEqual(list(item), EDGE_FIELDS)
            self.assertEqual(item["retrieved_at"], data["retrieved_at"])
        self.assertEqual(raw.count(b"\n"), 1)

    def test_cli_citation_neighbors_defaults_to_both_and_needs_no_database(self):
        transport = FakeTransport(
            FakeResponse(payload=work_payload("W100", ["https://openalex.org/W201"])),
            FakeResponse(payload=reverse_payload([citing_work("W301")], count=1)),
        )
        env_without_db = {
            key: value for key, value in os.environ.items() if key != "ARLE_DB"
        }
        with mock.patch.dict(os.environ, env_without_db, clear=True):
            with mock.patch.object(openalex, "default_transport", transport):
                code, payload, _raw = run_cli(
                    ["citation-neighbors", "--openalex-id", "W100"]
                )

        self.assertEqual(code, 0)
        data = payload["data"]
        self.assertEqual(data["direction"], "both")
        self.assertEqual(data["limit"], 10)
        self.assertEqual(data["depth"], 1)
        self.assertEqual(len(data["edges"]), 2)
        self.assertEqual(len(transport.requests), 2)

    def test_cli_citation_neighbors_does_not_create_a_database(self):
        db_path = ROOT / f".arle-t13-should-not-exist-{uuid.uuid4().hex}.sqlite"
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        self.assertFalse(db_path.exists())

        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                [
                    "--db",
                    os.fspath(db_path),
                    "citation-neighbors",
                    "--openalex-id",
                    "W100",
                    "--direction",
                    "forward",
                ]
            )

        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["total"], 0)
        self.assertFalse(db_path.exists())

    def test_cli_citation_neighbors_invalid_limit_is_an_error_envelope_without_request(self):
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                [
                    "citation-neighbors",
                    "--openalex-id",
                    "W100",
                    "--direction",
                    "forward",
                    "--limit",
                    "0",
                ]
            )

        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual([error["code"] for error in payload["errors"]], ["invalid_limit"])
        self.assertEqual(transport.requests, [])

    def test_cli_citation_neighbors_missing_id_and_non_integer_limit_are_usage_errors(self):
        for argv in (
            ["citation-neighbors"],
            ["citation-neighbors", "--openalex-id", "W100", "--limit", "nope"],
        ):
            with self.subTest(argv=argv):
                code, payload, _raw = run_cli(argv)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [error["code"] for error in payload["errors"]], ["usage_error"]
                )

    def test_cli_citation_neighbors_provider_failure_becomes_error_envelope(self):
        transport = FakeTransport(FakeResponse(400))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                ["citation-neighbors", "--openalex-id", "W100", "--direction", "forward"]
            )

        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(
            [error["code"] for error in payload["errors"]], ["openalex_http_error"]
        )
        self.assertEqual(len(transport.requests), 1)

    def test_cli_citation_neighbors_invalid_direction_is_an_error_envelope(self):
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                [
                    "citation-neighbors",
                    "--openalex-id",
                    "W100",
                    "--direction",
                    "sideways",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(
            [error["code"] for error in payload["errors"]], ["invalid_direction"]
        )
        self.assertEqual(transport.requests, [])

    def test_cli_citation_neighbors_rejects_depth_above_one(self):
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                [
                    "citation-neighbors",
                    "--openalex-id",
                    "W100",
                    "--direction",
                    "forward",
                    "--depth",
                    "2",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(
            [error["code"] for error in payload["errors"]], ["invalid_depth"]
        )
        self.assertEqual(transport.requests, [])

    def test_cli_help_lists_citation_neighbors(self):
        help_text = arle_cli.build_parser().format_help()
        self.assertIn("citation-neighbors", help_text)
        self.assertIn("discover", help_text)

    def test_cli_edges_carry_no_supporting_or_contrasting_claim(self):
        transport = FakeTransport(
            FakeResponse(payload=work_payload("W100", ["https://openalex.org/W201"])),
            FakeResponse(payload=reverse_payload([citing_work("W301")], count=1)),
        )
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, raw = run_cli(
                ["citation-neighbors", "--openalex-id", "W100", "--direction", "both"]
            )

        self.assertEqual(code, 0)
        for item in payload["data"]["edges"]:
            self.assertEqual(list(item), EDGE_FIELDS)
            self.assertEqual(item["relation"], "cites")
            self.assertNotIn("supporting", item)
            self.assertNotIn("contrasting", item)
        lowered = raw.decode("utf-8").casefold()
        self.assertNotIn("supporting", lowered)
        self.assertNotIn("contrasting", lowered)

    def test_cli_citation_neighbors_reads_api_key_from_environment_without_echoing_it(self):
        secret = "cli-citation-secret-key-789"
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        with mock.patch.dict(os.environ, {"ARLE_OPENALEX_API_KEY": secret}):
            with mock.patch.object(openalex, "default_transport", transport):
                code, payload, raw = run_cli(
                    ["citation-neighbors", "--openalex-id", "W100", "--direction", "forward"]
                )

        self.assertEqual(code, 0)
        self.assertEqual(
            transport.requests[0].get_header("Authorization"), f"Bearer {secret}"
        )
        self.assertNotIn(secret.encode("utf-8"), raw)
        self.assertNotIn(secret, transport.requests[0].full_url)

    def test_cli_citation_neighbors_accepts_url_form_openalex_id(self):
        transport = FakeTransport(FakeResponse(payload=work_payload("W100", [])))
        with mock.patch.object(openalex, "default_transport", transport):
            code, payload, _raw = run_cli(
                [
                    "citation-neighbors",
                    "--openalex-id",
                    "https://openalex.org/W100",
                    "--direction",
                    "forward",
                ]
            )

        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["openalex_id"], "W100")
        self.assertEqual(
            transport.requests[0].full_url, "https://api.openalex.org/works/W100"
        )


if __name__ == "__main__":
    unittest.main()
