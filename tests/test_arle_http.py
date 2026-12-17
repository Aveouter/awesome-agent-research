"""Offline acceptance tests for T19: versioned local ARLE HTTP API.

Every SQLite database, fixture, document and HTTP exchange stays in a temporary
directory on an ephemeral loopback port.  The server is exercised over real TCP
sockets but never binds a non-loopback address and never calls a network model.
"""
from __future__ import annotations

import http.client
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from arle import cli as arle_cli  # noqa: E402
from arle.api.http import (  # noqa: E402
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_BODY_BYTES,
    OPENAPI_DOCUMENT,
    create_server,
)
from arle.catalog import work_id_for_alias  # noqa: E402
from arle.errors import ArleError  # noqa: E402

PROPOSITION = "SyntheticLM reaches 75% accuracy on the MiniBench test split."
WORK = {
    "title": "Synthetic HTTP Verification Study",
    "year": 2024,
    "aliases": ["arxiv:2401.19001"],
}
DOCUMENT = (
    "<h1>Results</h1>\n"
    "<p>SyntheticLM reaches 75% accuracy on the MiniBench test split under a "
    "1024-token budget.</p>\n"
    "<p>A replication with the same settings found 62% accuracy on the "
    "MiniBench test split.</p>\n"
    "<h2>Limitations</h2>\n"
    "<p>The synthetic study reports no variance and supplies no error bars.</p>\n"
)
ENVELOPE_KEYS = ["schema_version", "data", "warnings", "errors"]
UNSET = object()


def _temporary_directory() -> Path:
    # tempfile.mkdtemp(mode=0o700) can create an ACL a confined Windows token
    # cannot write into; Path.mkdir under the system temp directory inherits it.
    path = Path(tempfile.gettempdir()) / ("arle-t19-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _run_cli(argv):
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


def _lookup_ref(document, ref):
    node = document
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    return node


def _collect_refs(node):
    found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                found.append(value)
            else:
                found.extend(_collect_refs(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_collect_refs(item))
    return found


class HttpApiTestBase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self.work_id = work_id_for_alias(WORK["aliases"][0])
        fixture = self.tmp / "fixture.json"
        fixture.write_text(
            json.dumps({"works": [WORK]}, ensure_ascii=False), encoding="utf-8"
        )
        code, payload, raw = _run_cli(
            ["--db", str(self.db), "seed-fixture", "--fixture", str(fixture)]
        )
        self.assertEqual(code, 0, raw.decode("utf-8"))
        self.assertEqual(payload["data"]["works_inserted"], 1)

        document = self.tmp / "paper.html"
        document.write_text(DOCUMENT, encoding="utf-8", newline="")
        code, payload, raw = _run_cli(
            [
                "--db",
                str(self.db),
                "ingest",
                "--work-id",
                self.work_id,
                "--input",
                str(document),
            ]
        )
        self.assertEqual(code, 0, raw.decode("utf-8"))
        self.ingested = payload["data"]
        self.passages = self.ingested["passages"]
        self.assertEqual(len(self.passages), 3)

        self.server = create_server(str(self.db), host="127.0.0.1", port=0)
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
            name="arle-t19-http-test",
        )
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_address[1]

    def _stop_server(self):
        thread = getattr(self, "thread", None)
        server = getattr(self, "server", None)
        if server is None:
            return
        if thread is not None and thread.is_alive():
            server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(timeout=10)
            if thread.is_alive():
                raise AssertionError("HTTP server thread did not stop cleanly")

    # --- CLI helper ------------------------------------------------------
    def run_cli_ok(self, *args):
        code, payload, raw = _run_cli(["--db", str(self.db), *args])
        self.assertEqual(code, 0, raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [], raw.decode("utf-8"))
        return payload

    # --- HTTP helper -----------------------------------------------------
    def request(self, method, path, payload=UNSET, raw_body=None, headers=None):
        sent_headers = {}
        if raw_body is None and payload is not UNSET:
            raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if raw_body is not None:
            sent_headers["Content-Type"] = "application/json"
        if headers:
            sent_headers.update(headers)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.request(method, path, body=raw_body, headers=sent_headers)
            response = connection.getresponse()
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8")), response.headers, raw
        finally:
            connection.close()

    def assert_success(self, status, payload, raw):
        self.assertEqual(status, 200, raw.decode("utf-8"))
        self.assertEqual(
            list(payload), ENVELOPE_KEYS, "HTTP success envelope must match T06"
        )
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [], raw.decode("utf-8"))
        self.assertIsInstance(payload["warnings"], list)
        self.assertIsInstance(payload["data"], dict)

    def assert_error(self, response, status, code=None):
        observed, payload, headers, raw = response
        self.assertEqual(observed, status, raw.decode("utf-8"))
        self.assertEqual(list(payload), ENVELOPE_KEYS)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertIsNone(payload["data"], raw.decode("utf-8"))
        self.assertIsInstance(payload["warnings"], list)
        self.assertTrue(payload["errors"], raw.decode("utf-8"))
        for item in payload["errors"]:
            self.assertEqual(set(item), {"code", "message"})
        if code is not None:
            self.assertEqual(payload["errors"][0]["code"], code)
        return payload

    # --- T15 request fixture ---------------------------------------------
    def verification_request(self):
        passage = self.passages[0]
        passage_id = passage["passage_id"]
        return {
            "schema_version": "1.0",
            "work_id": self.work_id,
            "claim": {
                "claim_id": "c1",
                "kind": "author_report",
                "proposition": PROPOSITION,
                "scope": {
                    "model": "SyntheticLM",
                    "dataset": "MiniBench",
                    "split": "test",
                    "metric": "accuracy",
                    "unit": "%",
                    "budget": "1024-token budget",
                },
                "fields": [
                    {
                        "name": "accuracy",
                        "value": 75,
                        "evidence_ids": [passage_id],
                        "status": "reported",
                    }
                ],
                "evidence_ids": [passage_id],
                "assessment": "unverified",
            },
            "evidence": [
                {
                    "evidence_id": passage_id,
                    "work_id": self.work_id,
                    "version_id": passage["version_id"],
                    "locator": passage["locator"],
                    "content_sha256": passage["content_sha256"],
                    "access_status": "accessible",
                }
            ],
        }


class HttpApiContractTests(HttpApiTestBase):
    def test_serve_http_command_is_discovered_with_loopback_defaults(self):
        parser = arle_cli.build_parser()
        subparsers = [
            action
            for action in parser._actions
            if isinstance(action, arle_cli.argparse._SubParsersAction)
        ]
        self.assertEqual(len(subparsers), 1)
        self.assertIn("serve-http", subparsers[0].choices)
        args = parser.parse_args(["--db", str(self.db), "serve-http"])
        self.assertEqual(args.command, "serve-http")
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, DEFAULT_PORT)
        self.assertFalse(args.allow_non_loopback)
        self.assertTrue(callable(args.handler))

    def test_openapi_json_is_a_fixed_complete_contract(self):
        status, document, headers, raw = self.request("GET", "/openapi.json")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(document, OPENAPI_DOCUMENT)
        self.assertTrue(document["openapi"].startswith("3."))
        self.assertEqual(
            set(document["paths"]),
            {
                "/search-papers",
                "/search-passages",
                "/verify-claim",
                "/research",
                "/runs/{run_id}",
                "/openapi.json",
            },
        )
        self.assertEqual(document["x-arle-api-version"], "v1")
        self.assertEqual(document["x-arle-max-body-bytes"], MAX_BODY_BYTES)
        self.assertEqual(document["x-arle-default-host"], "127.0.0.1")
        for path in ("/search-papers", "/search-passages", "/verify-claim", "/research"):
            self.assertEqual(set(document["paths"][path]), {"post"})
        self.assertEqual(set(document["paths"]["/runs/{run_id}"]), {"get"})
        self.assertEqual(set(document["paths"]["/openapi.json"]), {"get"})
        self.assertNotIn("servers", document)
        for ref in _collect_refs(document):
            self.assertTrue(ref.startswith("#/"), ref)
            _lookup_ref(document, ref)

        status2, document2, _headers, raw2 = self.request("GET", "/openapi.json")
        self.assertEqual(status2, 200)
        self.assertEqual(document2, document)
        self.assertEqual(raw2, raw)

    def test_search_papers_success_matches_cli_envelope(self):
        body = {"query": "synthetic", "limit": 10}
        status, payload, headers, raw = self.request("POST", "/search-papers", body)
        self.assert_success(status, payload, raw)
        expected = self.run_cli_ok("search-papers", "--query", "synthetic", "--limit", "10")
        self.assertEqual(payload, expected)
        self.assertEqual(payload["data"]["query"], "synthetic")
        self.assertEqual(payload["data"]["limit"], 10)
        self.assertEqual(payload["data"]["total"], 1)
        self.assertEqual(len(payload["data"]["works"]), 1)
        self.assertEqual(payload["data"]["works"][0]["work_id"], self.work_id)

        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic"}
        )
        self.assert_success(status, payload, raw)
        self.assertEqual(
            payload, self.run_cli_ok("search-papers", "--query", "synthetic")
        )

PACKAGE_KEYS = [
    "schema_version",
    "run_id",
    "question",
    "corpus_snapshot",
    "papers",
    "claims",
    "evidence",
    "comparisons",
    "citations",
    "open_questions",
    "search_protocol",
    "execution",
]
RESEARCH_QUESTION = "What accuracy does SyntheticLM report on the MiniBench test split?"


class HttpApiEndpointsTests(HttpApiTestBase):
    def test_search_passages_success_matches_cli_envelope(self):
        body = {
            "query": "SyntheticLM",
            "k": 2,
            "work_id": self.work_id,
            "section": "Results",
        }
        status, payload, headers, raw = self.request("POST", "/search-passages", body)
        self.assert_success(status, payload, raw)
        expected = self.run_cli_ok(
            "search-passages",
            "--query",
            "SyntheticLM",
            "--k",
            "2",
            "--work-id",
            self.work_id,
            "--section",
            "Results",
        )
        self.assertEqual(payload, expected)
        self.assertEqual(payload["data"]["query"], "SyntheticLM")
        self.assertEqual(payload["data"]["k"], 2)
        self.assertEqual(payload["data"]["work_id"], self.work_id)
        self.assertEqual(payload["data"]["section"], "Results")
        self.assertGreaterEqual(payload["data"]["total"], 1)
        for hit in payload["data"]["results"]:
            self.assertEqual(
                set(hit),
                {
                    "work_id",
                    "version_id",
                    "passage_id",
                    "section",
                    "ordinal",
                    "locator",
                    "score",
                },
            )

        status, payload, _headers, raw = self.request(
            "POST", "/search-passages", {"query": "accuracy"}
        )
        self.assert_success(status, payload, raw)
        self.assertEqual(
            payload, self.run_cli_ok("search-passages", "--query", "accuracy")
        )

    def test_verify_claim_body_is_the_t15_request_and_data_matches_cli(self):
        request = self.verification_request()
        body = {"request": request, "max_tokens": 8000, "timeout": 5}
        status, payload, headers, raw = self.request("POST", "/verify-claim", body)
        self.assert_success(status, payload, raw)
        data = payload["data"]
        self.assertEqual(set(data), {"claim", "evidence", "checks"})
        claim = data["claim"]
        self.assertEqual(claim["work_id"], self.work_id)
        self.assertEqual(claim["proposition"], PROPOSITION)
        self.assertEqual(claim["provider"], "fake")
        self.assertEqual(claim["assessment"], "insufficient")
        self.assertNotEqual(claim["claim_id"], "c1")
        self.assertEqual(claim["evidence_ids"], [request["evidence"][0]["evidence_id"]])
        self.assertEqual(len(data["evidence"]), 1)
        self.assertEqual(data["evidence"][0]["relation"], "insufficient")
        self.assertTrue(data["checks"])

        reread = self.run_cli_ok("get-claim", "--claim-id", claim["claim_id"])
        self.assertEqual(reread["data"], data)
        # The HTTP data and the CLI verify-claim data share the same T15 shape.
        request_path = self.tmp / "verify-request.json"
        request_path.write_text(json.dumps(request), encoding="utf-8")
        cli = self.run_cli_ok(
            "verify-claim",
            "--input",
            str(request_path),
            "--max-tokens",
            "8000",
            "--timeout",
            "5",
        )
        self.assertEqual(set(cli["data"]), set(data))
        self.assertEqual(cli["data"]["claim"]["claim_id"], claim["claim_id"])

    def test_research_is_synchronous_and_get_run_matches_cli(self):
        body = {
            "question": RESEARCH_QUESTION,
            "max_papers": 2,
            "max_calls": 4,
            "max_tokens": 8000,
            "max_seconds": 30.0,
            "k": 2,
            "call_timeout": 5.0,
        }
        with mock.patch(
            "arle.providers.openalex.default_transport",
            side_effect=AssertionError("HTTP research must not call OpenAlex"),
        ):
            status, payload, headers, raw = self.request("POST", "/research", body)
        self.assert_success(status, payload, raw)
        package = payload["data"]
        self.assertEqual(list(package), PACKAGE_KEYS)
        self.assertEqual(package["schema_version"], "1.0")
        self.assertEqual(package["question"], RESEARCH_QUESTION)
        self.assertEqual(
            package["execution"]["budgets"],
            {
                "max_papers": 2,
                "max_calls": 4,
                "max_tokens": 8000,
                "max_seconds": 30.0,
                "k": 2,
                "call_timeout_seconds": 5.0,
            },
        )
        self.assertLessEqual(package["execution"]["usage"]["calls"], 4)
        self.assertFalse(package["search_protocol"]["external"]["enabled"])
        self.assertFalse(package["search_protocol"]["external"]["performed"])
        self.assertIn(
            package["execution"]["stop_reason"],
            {
                "completed",
                "insufficient_evidence",
                "budget_exhausted",
                "provider_error",
            },
        )
        run_id = package["run_id"]
        self.assertTrue(run_id)

        status, run_payload, _headers, raw = self.request(
            "GET", "/runs/" + run_id
        )
        self.assert_success(status, run_payload, raw)
        run_data = run_payload["data"]
        self.assertEqual(set(run_data), {"run", "package", "artifacts"})
        self.assertEqual(run_data["run"]["run_id"], run_id)
        self.assertEqual(run_data["package"], package)
        self.assertEqual(run_data["artifacts"][0]["kind"], "evidence_package")
        self.assertEqual(run_data["artifacts"][0]["content"], package)
        expected = self.run_cli_ok("get-research-run", "--run-id", run_id)
        self.assertEqual(run_payload, expected)
