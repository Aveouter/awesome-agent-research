"""Offline tests for T08 OpenAlex discovery.

Every HTTP exchange in this module goes through an injected fake transport;
no test opens a socket or touches a real research catalog or note.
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


if __name__ == "__main__":
    unittest.main()