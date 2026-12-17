"""Offline tests for T13 OpenAlex citation-neighborhood (depth 1) edges.

Every HTTP exchange in this module goes through an injected fake transport;
no test opens a socket or touches a real research catalog, note or database.
"""
from __future__ import annotations

import json
import sys
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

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


if __name__ == "__main__":
    unittest.main()
