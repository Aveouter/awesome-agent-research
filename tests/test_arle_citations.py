"""Offline tests for T13 OpenAlex citation-neighborhood (depth 1) edges.

Every HTTP exchange in this module goes through an injected fake transport;
no test opens a socket or touches a real research catalog, note or database.
"""
from __future__ import annotations

import json
import sys
import unittest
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


if __name__ == "__main__":
    unittest.main()
