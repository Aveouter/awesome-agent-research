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


if __name__ == "__main__":
    unittest.main()
