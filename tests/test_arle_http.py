"""Offline acceptance tests for T19: versioned local ARLE HTTP API.

Every SQLite database, fixture, document and HTTP exchange stays in a temporary
directory on an ephemeral loopback port.  The server is exercised over real TCP
sockets but never binds a non-loopback address and never calls a network model.
"""
from __future__ import annotations

import http.client
import io
import json
import re
import shutil
import socket
import sqlite3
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


def _json_type_matches(value, expected):
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise AssertionError("unsupported schema type %r" % (expected,))


def _assert_matches_schema(document, schema, value, where="$"):
    """A deliberately small JSON Schema 2020-12 subset for the fixed contract."""
    if not isinstance(schema, dict):
        raise AssertionError("%s: schema must be an object" % where)
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise AssertionError("%s: unsupported ref %r" % (where, ref))
        _assert_matches_schema(document, _lookup_ref(document, ref), value, where)
    for index, sub in enumerate(schema.get("allOf", [])):
        _assert_matches_schema(document, sub, value, "%s.allOf[%d]" % (where, index))
    if "anyOf" in schema:
        failures = []
        for sub in schema["anyOf"]:
            try:
                _assert_matches_schema(document, sub, value, where)
            except AssertionError as exc:
                failures.append(str(exc))
            else:
                break
        else:
            raise AssertionError("%s: anyOf did not match: %s" % (where, failures[:2]))
    if "type" in schema:
        expected_types = schema["type"]
        if isinstance(expected_types, str):
            expected_types = [expected_types]
        if not any(_json_type_matches(value, item) for item in expected_types):
            raise AssertionError(
                "%s: expected type %r, got %r" % (where, expected_types, type(value).__name__)
            )
    if "const" in schema and value != schema["const"]:
        raise AssertionError("%s: expected const %r, got %r" % (where, schema["const"], value))
    if "enum" in schema and value not in schema["enum"]:
        raise AssertionError("%s: %r not in enum %r" % (where, value, schema["enum"]))
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise AssertionError("%s: shorter than minLength" % where)
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            raise AssertionError("%s: does not match pattern %r" % (where, schema["pattern"]))
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise AssertionError("%s: below minimum" % where)
        if "maximum" in schema and value > schema["maximum"]:
            raise AssertionError("%s: above maximum" % where)
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise AssertionError("%s: not above exclusiveMinimum" % where)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise AssertionError("%s: too few items" % where)
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise AssertionError("%s: too many items" % where)
        if "items" in schema:
            for index, item in enumerate(value):
                _assert_matches_schema(
                    document, schema["items"], item, "%s[%d]" % (where, index)
                )
    if isinstance(value, dict):
        for name in schema.get("required", []):
            if name not in value:
                raise AssertionError("%s: missing required property %r" % (where, name))
        properties = schema.get("properties", {})
        for name, item in value.items():
            if name in properties:
                _assert_matches_schema(
                    document, properties[name], item, "%s.%s" % (where, name)
                )
            elif schema.get("additionalProperties") is False:
                raise AssertionError("%s: unexpected property %r" % (where, name))
            elif isinstance(schema.get("additionalProperties"), dict):
                _assert_matches_schema(
                    document, schema["additionalProperties"], item, "%s.%s" % (where, name)
                )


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

    def raw_request(
        self,
        method,
        target,
        *,
        headers=None,
        body=b"",
        auto_host=True,
        auto_length=True,
    ):
        """Send raw HTTP bytes and parse one JSON response envelope."""
        sent = list(headers or [])
        names = {name.lower() for name, _value in sent}
        if auto_host and "host" not in names:
            sent.append(("Host", "127.0.0.1:%d" % self.port))
        if "connection" not in names:
            sent.append(("Connection", "close"))
        if auto_length and "content-length" not in names and method == "POST":
            sent.append(("Content-Length", str(len(body))))
        head = [("%s %s HTTP/1.1" % (method, target)).encode("ascii")]
        for name, value in sent:
            head.append(name.encode("ascii") + b": " + str(value).encode("latin-1"))
        payload_bytes = b"\r\n".join(head) + b"\r\n\r\n" + body
        with socket.create_connection(("127.0.0.1", self.port), timeout=15) as sock:
            sock.sendall(payload_bytes)
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        raw = b"".join(chunks)
        response_head, separator, response_body = raw.partition(b"\r\n\r\n")
        if not separator:
            raise AssertionError("server returned no HTTP response: %r" % (raw[:200],))
        status = int(response_head.split(b" ", 2)[1])
        payload = (
            json.loads(response_body.decode("utf-8")) if response_body else None
        )
        return status, payload, response_head, raw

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
                "/runs/{id}",
                "/openapi.json",
            },
        )
        self.assertEqual(document["x-arle-api-version"], "v1")
        self.assertEqual(document["x-arle-max-body-bytes"], MAX_BODY_BYTES)
        self.assertEqual(document["x-arle-default-host"], "127.0.0.1")
        for path in ("/search-papers", "/search-passages", "/verify-claim", "/research"):
            self.assertEqual(set(document["paths"][path]), {"post"})
        self.assertEqual(set(document["paths"]["/runs/{id}"]), {"get"})
        self.assertEqual(set(document["paths"]["/openapi.json"]), {"get"})
        self.assertNotIn("servers", document)
        for ref in _collect_refs(document):
            self.assertTrue(ref.startswith("#/"), ref)
            _lookup_ref(document, ref)
        common_post_responses = {"200", "400", "403", "405", "411", "413", "415", "500"}
        for path in ("/search-papers", "/search-passages", "/research"):
            self.assertEqual(
                set(document["paths"][path]["post"]["responses"]), common_post_responses
            )
        self.assertEqual(
            set(document["paths"]["/verify-claim"]["post"]["responses"]),
            common_post_responses | {"404"},
        )
        self.assertEqual(
            set(document["paths"]["/runs/{id}"]["get"]["responses"]),
            {"200", "400", "403", "404", "405", "500"},
        )
        self.assertEqual(
            set(document["paths"]["/openapi.json"]["get"]["responses"]),
            {"200", "400", "403", "405", "500"},
        )

        status2, document2, _headers, raw2 = self.request("GET", "/openapi.json")
        self.assertEqual(status2, 200)
        self.assertEqual(document2, document)
        self.assertEqual(raw2, raw)

    def test_live_success_responses_conform_to_openapi_schemas(self):
        def check(path, method, payload):
            schema = OPENAPI_DOCUMENT["paths"][path][method]["responses"]["200"][
                "content"
            ]["application/json"]["schema"]
            _assert_matches_schema(OPENAPI_DOCUMENT, schema, payload)

        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic", "limit": 1}
        )
        self.assert_success(status, payload, raw)
        check("/search-papers", "post", payload)

        status, payload, _headers, raw = self.request(
            "POST", "/search-passages", {"query": "accuracy", "k": 2}
        )
        self.assert_success(status, payload, raw)
        check("/search-passages", "post", payload)

        status, payload, _headers, raw = self.request(
            "POST",
            "/verify-claim",
            {"request": self.verification_request(), "max_tokens": 8000, "timeout": 5},
        )
        self.assert_success(status, payload, raw)
        check("/verify-claim", "post", payload)
        # T15 claim-level checks deliberately have evidence_id null; the fixed
        # contract must describe that real response shape (still required).
        self.assertTrue(
            any(item["evidence_id"] is None for item in payload["data"]["checks"]),
            "fixture must exercise a claim-level check with evidence_id null",
        )
        check_record = OPENAPI_DOCUMENT["components"]["schemas"]["CheckRecord"]
        self.assertIn("evidence_id", check_record["required"])
        self.assertEqual(
            check_record["properties"]["evidence_id"]["type"], ["string", "null"]
        )

        status, payload, _headers, raw = self.request(
            "POST",
            "/research",
            {
                "question": RESEARCH_QUESTION,
                "max_papers": 1,
                "max_calls": 0,
                "max_seconds": 30,
                "k": 1,
                "call_timeout": 5,
            },
        )
        self.assert_success(status, payload, raw)
        check("/research", "post", payload)
        run_id = payload["data"]["run_id"]

        status, run_payload, _headers, raw = self.request("GET", "/runs/" + run_id)
        self.assert_success(status, run_payload, raw)
        check("/runs/{id}", "get", run_payload)

        status, error_payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "   "}
        )
        self.assert_error((status, error_payload, None, raw), 400, "invalid_query")
        error_schema = OPENAPI_DOCUMENT["paths"]["/search-papers"]["post"][
            "responses"
        ]["400"]["content"]["application/json"]["schema"]
        _assert_matches_schema(OPENAPI_DOCUMENT, error_schema, error_payload)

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


class HttpApiErrorAndSecurityTests(HttpApiTestBase):
    def test_invalid_json_and_non_object_bodies_are_400_envelopes(self):
        raw_cases = [
            (b"{", "invalid_json"),
            (b"", "invalid_json"),
            (b"[]", "invalid_request"),
            (b"null", "invalid_request"),
            (b'{"query":"x","query":"y"}', "invalid_json"),
            (b'{"query":NaN}', "invalid_json"),
        ]
        for raw_body, code in raw_cases:
            with self.subTest(raw=raw_body):
                response = self.request(
                    "POST", "/search-papers", raw_body=raw_body
                )
                self.assert_error(response, 400, code)

    def test_validation_errors_use_core_codes_on_400(self):
        request = self.verification_request()
        cases = [
            ("/search-papers", {"query": "   "}, "invalid_query"),
            ("/search-papers", {}, "invalid_query"),
            ("/search-papers", {"query": "x", "limit": 0}, "invalid_limit"),
            ("/search-papers", {"query": "x", "limit": 1001}, "invalid_limit"),
            ("/search-passages", {"query": "   "}, "invalid_query"),
            ("/search-passages", {"query": "x", "k": 0}, "invalid_k"),
            ("/search-passages", {"query": "x", "work_id": 7}, "invalid_work_id"),
            ("/verify-claim", {"request": {}}, "invalid_verification_request"),
            ("/verify-claim", {}, "invalid_verification_request"),
            (
                "/verify-claim",
                {"request": request, "max_tokens": 0},
                "invalid_max_tokens",
            ),
            (
                "/verify-claim",
                {"request": request, "timeout": 0},
                "invalid_timeout",
            ),
            ("/research", {"question": "   "}, "invalid_question"),
            ("/research", {"question": "q", "max_papers": 0}, "invalid_max_papers"),
            ("/research", {"question": "q", "max_papers": True}, "invalid_max_papers"),
            ("/research", {"question": "q", "max_calls": -1}, "invalid_max_calls"),
            ("/research", {"question": "q", "max_tokens": 0}, "invalid_max_tokens"),
            ("/research", {"question": "q", "max_seconds": 0}, "invalid_max_seconds"),
            ("/research", {"question": "q", "k": 101}, "invalid_k"),
            ("/research", {"question": "q", "call_timeout": 0}, "invalid_timeout"),
        ]
        for path, body, code in cases:
            with self.subTest(path=path, body=body):
                response = self.request("POST", path, body)
                self.assert_error(response, 400, code)

    def test_no_path_db_provider_or_external_input_is_accepted(self):
        request = self.verification_request()
        cases = [
            ("/search-papers", {"query": "x", "db": "/tmp/evil.sqlite"}),
            ("/search-papers", {"query": "x", "path": "/etc/passwd"}),
            ("/search-passages", {"query": "x", "input": "/etc/passwd"}),
            ("/search-passages", {"query": "x", "file": "README.md"}),
            ("/verify-claim", {"request": request, "input": "/etc/passwd"}),
            (
                "/verify-claim",
                {"request": request, "provider": "openai-compatible"},
            ),
            ("/verify-claim", {"request": request, "model": "x"}),
            ("/research", {"question": "q", "external": True}),
            ("/research", {"question": "q", "provider": "openai-compatible"}),
            ("/research", {"question": "q", "db": "/tmp/evil.sqlite"}),
            ("/research", {"question": "q", "model": "x"}),
        ]
        before = self.db.read_bytes()
        for path, body in cases:
            with self.subTest(path=path, body=body):
                response = self.request("POST", path, body)
                self.assert_error(response, 400, "invalid_request")
        self.assertEqual(self.db.read_bytes(), before)

        response = self.request(
            "POST", "/search-papers?db=/tmp/evil.sqlite", {"query": "synthetic"}
        )
        self.assert_error(response, 400, "invalid_request")
        response = self.request("GET", "/openapi.json?path=/etc/passwd")
        self.assert_error(response, 400, "invalid_request")

    def test_unknown_routes_and_unknown_runs_are_404_envelopes(self):
        self.assert_error(self.request("GET", "/no-such-route"), 404, "not_found")
        self.assert_error(
            self.request("POST", "/no-such-route", {"query": "x"}),
            404,
            "not_found",
        )
        self.assert_error(self.request("GET", "/runs/"), 404, "not_found")
        self.assert_error(self.request("GET", "/runs/a/b"), 404, "not_found")
        self.assert_error(
            self.request("GET", "/runs/does-not-exist"), 404, "research_run_not_found"
        )

    def test_path_traversal_attempts_are_404_and_never_read_files(self):
        attempts = [
            "/runs/../../etc/passwd",
            "/runs/..%2F..%2Fetc%2Fpasswd",
            "/runs/%2e%2e%2f%2e%2e%2fetc%2fpasswd",
            "/runs/..%5C..%5Cwindows%5Cwin.ini",
            "/runs/C:%5CWindows%5Cwin.ini",
            "/runs/%2e%2e",
            "/runs/%2F",
            "/runs/%00",
            "/../src/arle/api/http.py",
            "/%2e%2e/README.md",
        ]
        for path in attempts:
            with self.subTest(path=path):
                status, payload, _headers, raw = self.request("GET", path)
                self.assertIn(status, {400, 404}, raw.decode("utf-8"))
                self.assertEqual(list(payload), ENVELOPE_KEYS)
                self.assertIsNone(payload["data"])
                self.assertTrue(payload["errors"])
                self.assertNotIn(b"def _make_openapi", raw)
                self.assertNotIn(b"root:", raw)
                self.assertNotIn(b"extensions", raw)

    def test_body_size_limit_is_exactly_one_mebibyte(self):
        prefix = b'{"query":"'
        suffix = b'"}'
        padding = MAX_BODY_BYTES - len(prefix) - len(suffix)
        exact = prefix + (b"a" * padding) + suffix
        self.assertEqual(len(exact), MAX_BODY_BYTES)
        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", raw_body=exact
        )
        self.assert_success(status, payload, raw)
        self.assertEqual(payload["data"]["total"], 0)

        too_large = prefix + (b"a" * (padding + 1)) + suffix
        self.assertEqual(len(too_large), MAX_BODY_BYTES + 1)
        response = self.request("POST", "/search-papers", raw_body=too_large)
        self.assert_error(response, 413, "payload_too_large")
        # The 413 closes the connection but leaves the loopback server usable.
        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic"}
        )
        self.assert_success(status, payload, raw)

    def test_larger_oversized_bodies_also_receive_413(self):
        for size in (2 * MAX_BODY_BYTES, 4 * MAX_BODY_BYTES):
            with self.subTest(size=size):
                response = self.request(
                    "POST", "/search-papers", raw_body=b"x" * size
                )
                self.assert_error(response, 413, "payload_too_large")
        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic"}
        )
        self.assert_success(status, payload, raw)

    def test_concurrent_write_endpoints_are_serialized_and_both_persist(self):
        body = {
            "question": RESEARCH_QUESTION,
            "max_papers": 1,
            "max_calls": 0,
            "max_seconds": 10,
            "k": 1,
            "call_timeout": 5,
        }

        def once(unused):
            return self.request("POST", "/research", body)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(once, range(2)))
        run_ids = []
        for status, payload, _headers, raw in responses:
            self.assert_success(status, payload, raw)
            self.assertEqual(payload["data"]["execution"]["usage"]["calls"], 0)
            run_ids.append(payload["data"]["run_id"])
        self.assertEqual(len(set(run_ids)), 2)
        connection = sqlite3.connect(str(self.db))
        try:
            count = connection.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 2)

    def test_host_header_must_match_actual_loopback_authority(self):
        for host in (
            "localhost:%d" % self.port,
            "127.0.0.1:%d" % self.port,
            "127.0.0.2:%d" % self.port,
            "[::1]:%d" % self.port,
            "LOCALHOST:%d" % self.port,
        ):
            with self.subTest(host=host):
                status, payload, _headers, raw = self.request(
                    "GET", "/openapi.json", headers={"Host": host}
                )
                self.assertEqual(status, 200, raw.decode("utf-8"))
                self.assertEqual(payload.get("openapi"), OPENAPI_DOCUMENT["openapi"])

        other_port = self.port + 1 if self.port < 65535 else self.port - 1
        rejected = [
            "evil.example:%d" % self.port,
            "evil.example:9999",
            "127.0.0.1:%d" % other_port,
            "127.0.0.1",
            "localhost",
            "",
            "localhost:%d@evil.example" % self.port,
            "127.0.0.1:%d/x" % self.port,
        ]
        for host in rejected:
            with self.subTest(rejected=host):
                response = self.request(
                    "GET", "/openapi.json", headers={"Host": host}
                )
                self.assert_error(response, 403, "invalid_host")

        missing = self.raw_request("GET", "/openapi.json", auto_host=False)
        self.assert_error(missing, 403, "invalid_host")
        duplicate = self.raw_request(
            "GET",
            "/openapi.json",
            headers=[
                ("Host", "127.0.0.1:%d" % self.port),
                ("Host", "127.0.0.1:%d" % self.port),
            ],
        )
        self.assert_error(duplicate, 403, "invalid_host")
        status, payload, _headers, raw = self.request("GET", "/openapi.json")
        self.assertEqual(status, 200, raw.decode("utf-8"))

    def test_post_requires_application_json_content_type(self):
        for content_type in (
            "application/json; charset=utf-8",
            "APPLICATION/JSON",
        ):
            with self.subTest(content_type=content_type):
                status, payload, _headers, raw = self.request(
                    "POST",
                    "/search-papers",
                    raw_body=b'{"query":"synthetic"}',
                    headers={"Content-Type": content_type},
                )
                self.assert_success(status, payload, raw)
        for content_type in (
            "text/plain",
            "application/x-www-form-urlencoded",
            "application/json-patch+json",
            "application/jsonx",
            "",
        ):
            with self.subTest(content_type=content_type):
                response = self.request(
                    "POST",
                    "/search-papers",
                    raw_body=b'{"query":"synthetic"}',
                    headers={"Content-Type": content_type},
                )
                self.assert_error(response, 415, "unsupported_media_type")
        missing = self.raw_request(
            "POST", "/search-papers", body=b'{"query":"synthetic"}'
        )
        self.assert_error(missing, 415, "unsupported_media_type")
        duplicate = self.raw_request(
            "POST",
            "/search-papers",
            body=b'{"query":"synthetic"}',
            headers=[
                ("Content-Type", "application/json"),
                ("Content-Type", "text/plain"),
            ],
        )
        self.assert_error(duplicate, 415, "unsupported_media_type")
        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic"}
        )
        self.assert_success(status, payload, raw)

    def test_absolute_form_targets_and_empty_query_marker_are_rejected(self):
        body = b'{"query":"synthetic"}'
        absolute = self.raw_request(
            "POST",
            "http://127.0.0.1:%d/search-papers" % self.port,
            headers=[("Content-Type", "application/json")],
            body=body,
        )
        self.assert_error(absolute, 400, "invalid_request")
        absolute_get = self.raw_request(
            "GET", "http://127.0.0.1:%d/openapi.json" % self.port
        )
        self.assert_error(absolute_get, 400, "invalid_request")
        protocol_relative = self.raw_request("GET", "//openapi.json")
        self.assert_error(protocol_relative, 400, "invalid_request")

        empty_query = self.request(
            "POST", "/search-papers?", {"query": "synthetic"}
        )
        self.assert_error(empty_query, 400, "invalid_request")
        empty_get_query = self.request("GET", "/openapi.json?")
        self.assert_error(empty_get_query, 400, "invalid_request")
        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic"}
        )
        self.assert_success(status, payload, raw)

    def test_invalid_or_extreme_content_length_keeps_t06_envelope(self):
        bad_values = ["abc", "-1", "+5", "1, 1", "5" * 5000, "\u00b2"]
        for value in bad_values:
            with self.subTest(content_length=value[:20]):
                response = self.raw_request(
                    "POST",
                    "/search-papers",
                    headers=[
                        ("Content-Type", "application/json"),
                        ("Content-Length", value),
                    ],
                )
                self.assert_error(response, 400, "invalid_content_length")
        status, payload, _headers, raw = self.request(
            "POST", "/search-papers", {"query": "synthetic"}
        )
        self.assert_success(status, payload, raw)

    def test_core_arlerror_database_failure_maps_to_500(self):
        connection = sqlite3.connect(str(self.db))
        try:
            connection.execute(
                "CREATE TRIGGER t19_fail_claim_insert BEFORE INSERT ON claims "
                "BEGIN SELECT RAISE(ABORT, 't19 simulated claim write failure'); END"
            )
            connection.commit()
        finally:
            connection.close()
        response = self.request(
            "POST", "/verify-claim", {"request": self.verification_request()}
        )
        self.assert_error(response, 500, "database_error")

    def test_core_arlerror_research_run_corrupt_maps_to_500(self):
        status, payload, _headers, raw = self.request(
            "POST",
            "/research",
            {
                "question": RESEARCH_QUESTION,
                "max_papers": 1,
                "max_calls": 0,
                "max_seconds": 30,
                "k": 1,
                "call_timeout": 5,
            },
        )
        self.assert_success(status, payload, raw)
        run_id = payload["data"]["run_id"]
        connection = sqlite3.connect(str(self.db))
        try:
            connection.execute(
                "UPDATE research_artifacts SET content = ? WHERE run_id = ?",
                ("not valid json", run_id),
            )
            connection.commit()
        finally:
            connection.close()
        response = self.request("GET", "/runs/" + run_id)
        self.assert_error(response, 500, "research_run_corrupt")

    def test_unknown_core_arlerror_maps_to_500(self):
        with mock.patch(
            "arle.api.http.search_works",
            side_effect=ArleError("unexpected_core_failure", "simulated server bug"),
        ):
            response = self.request("POST", "/search-papers", {"query": "x"})
        self.assert_error(response, 500, "unexpected_core_failure")

    def test_missing_content_length_is_411_envelope(self):
        response = self.raw_request(
            "POST",
            "/search-papers",
            headers=[("Content-Type", "application/json")],
            auto_length=False,
        )
        self.assert_error(response, 411, "length_required")

    def test_wrong_method_is_405_with_allow_header(self):
        for method, path, allow in [
            ("GET", "/search-papers", "POST"),
            ("POST", "/openapi.json", "GET"),
            ("POST", "/runs/anything", "GET"),
            ("PUT", "/search-passages", "POST"),
            ("DELETE", "/research", "POST"),
        ]:
            with self.subTest(method=method, path=path):
                response = self.request(
                    method, path, {"query": "x"} if method != "GET" else UNSET
                )
                self.assert_error(response, 405, "method_not_allowed")
                self.assertEqual(response[2]["Allow"], allow)

    def test_verify_claim_unknown_work_is_404(self):
        request = self.verification_request()
        request["work_id"] = "missing-work"
        response = self.request("POST", "/verify-claim", {"request": request})
        self.assert_error(response, 404, "work_not_found")

    def test_internal_failures_still_use_the_t06_error_envelope(self):
        with mock.patch(
            "arle.api.http.search_works",
            side_effect=sqlite3.OperationalError("simulated ledger failure"),
        ):
            response = self.request("POST", "/search-papers", {"query": "x"})
        self.assert_error(response, 500, "database_error")

        with mock.patch(
            "arle.api.http.search_works", side_effect=RuntimeError("simulated bug")
        ):
            response = self.request("POST", "/search-papers", {"query": "x"})
        payload = self.assert_error(response, 500, "internal_error")
        self.assertIn("RuntimeError", payload["errors"][0]["message"])

    def test_non_loopback_bind_is_rejected_unless_explicitly_allowed(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for host in ("0.0.0.0", "192.0.2.10", "example.com", ""):
            with self.subTest(host=host):
                with self.assertRaises(ArleError) as caught:
                    create_server(str(self.db), host=host, port=0)
                self.assertEqual(caught.exception.code, "invalid_host")
        with self.assertRaises(ArleError) as caught:
            create_server(str(self.db), host="127.0.0.1", port=70000)
        self.assertEqual(caught.exception.code, "invalid_port")

        probe = create_server(str(self.db), port=0)
        try:
            self.assertEqual(probe.server_address[0], "127.0.0.1")
        finally:
            probe.server_close()

        code, payload, _raw = _run_cli(
            [
                "--db",
                str(self.db),
                "serve-http",
                "--host",
                "0.0.0.0",
                "--port",
                "0",
            ]
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["errors"][0]["code"], "invalid_host")
        parser = arle_cli.build_parser()
        args = parser.parse_args(
            [
                "--db",
                str(self.db),
                "serve-http",
                "--host",
                "0.0.0.0",
                "--allow-non-loopback",
            ]
        )
        self.assertTrue(args.allow_non_loopback)

    def test_concurrent_requests_use_independent_connections_and_clean_shutdown(self):
        def one(index):
            if index % 3 == 0:
                return self.request(
                    "POST", "/search-papers", {"query": "synthetic", "limit": 5}
                )
            if index % 3 == 1:
                return self.request(
                    "POST", "/search-passages", {"query": "accuracy", "k": 2}
                )
            return self.request("GET", "/openapi.json")

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(one, range(16)))
        for index, (status, payload, _headers, raw) in enumerate(results):
            self.assertEqual(status, 200, raw.decode("utf-8"))
            if index % 3 != 2:
                self.assertEqual(payload["errors"], [])
                self.assertEqual(payload["schema_version"], "1.0")
        # Every request finished before shutdown; shutdown() returns and the
        # serve_forever thread joins, proving no listener/thread was leaked.
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.server.socket.fileno(), -1)