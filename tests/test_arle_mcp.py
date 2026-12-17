"""Offline acceptance tests for T20: standard MCP server literature tools.

Every database, document and provider lives in a temporary directory. The
SDK-dependent integration tests run only when the optional ``mcp`` extra is
importable; the contract tests run with the standard library alone.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from arle import cli as arle_cli  # noqa: E402

try:  # the SDK-dependent tests run only when the optional [mcp] extra exists
    import mcp as _mcp_sdk  # noqa: F401

    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

TOOL_NAMES = [
    "search_papers",
    "search_passages",
    "get_evidence",
    "citation_neighbors",
    "extract",
    "verify_claim",
    "compare",
    "render_citations",
    "research",
    "get_run",
]


def _temporary_directory() -> Path:
    # tempfile.mkdtemp(mode=0o700) creates an ACL a confined Windows token
    # cannot write into; Path.mkdir inherits the writable temp ACL instead.
    path = Path(tempfile.gettempdir()) / ("arle-t20-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _walk_property_names(schema: object, prefix: str = "") -> list[str]:
    """Collect every JSON property name declared by an input schema."""
    names: list[str] = []
    if isinstance(schema, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, value in properties.items():
                names.append(key)
                names.extend(_walk_property_names(value, prefix + key + "."))
        items = schema.get("items")
        if isinstance(items, dict):
            names.extend(_walk_property_names(items, prefix + "[]."))
    return names


class McpToolSchemaTests(unittest.TestCase):
    """The list_tools contract, available without the optional SDK."""

    def setUp(self):
        from arle.api import mcp as mcp_api

        self.mcp = mcp_api

    def test_exposes_exactly_the_ten_literature_tools(self):
        self.assertEqual(list(self.mcp.tool_names()), TOOL_NAMES)

    def test_every_tool_has_a_closed_object_input_schema(self):
        for name in self.mcp.tool_names():
            definition = self.mcp.TOOLS[name]
            schema = definition.input_schema
            self.assertEqual(schema["type"], "object", name)
            self.assertIs(schema.get("additionalProperties"), False, name)
            self.assertIsInstance(schema.get("properties"), dict, name)
            self.assertTrue(definition.description.strip(), name)
            for required in schema.get("required", []):
                self.assertIn(required, schema["properties"], name)
            json.dumps(schema)

    def test_list_tools_returns_plain_mcp_tool_documents(self):
        documents = self.mcp.list_tools()
        self.assertEqual([item["name"] for item in documents], TOOL_NAMES)
        for item in documents:
            self.assertTrue(item["description"])
            self.assertEqual(item["inputSchema"]["type"], "object")
            self.assertIn("annotations", item)
            self.assertEqual(
                item["outputSchema"]["required"],
                ["schema_version", "data", "warnings", "errors"],
            )
        self.assertTrue(self.mcp.list_tools()[0]["annotations"]["readOnlyHint"])

    def test_schemas_describe_parameter_limits(self):
        props = lambda name: self.mcp.TOOLS[name].input_schema["properties"]
        self.assertEqual(props("search_papers")["limit"]["minimum"], 1)
        self.assertEqual(props("search_papers")["limit"]["maximum"], 1000)
        self.assertEqual(props("search_papers")["query"]["minLength"], 1)
        self.assertEqual(props("search_passages")["k"]["maximum"], 100)
        self.assertEqual(props("search_passages")["k"]["minimum"], 1)
        self.assertEqual(
            props("citation_neighbors")["direction"]["enum"],
            ["forward", "backward", "both"],
        )
        self.assertEqual(props("citation_neighbors")["depth"]["maximum"], 1)
        self.assertEqual(props("citation_neighbors")["limit"]["maximum"], 1000)
        self.assertEqual(props("extract")["k"]["maximum"], 100)
        self.assertEqual(props("extract")["max_tokens"]["minimum"], 1)
        self.assertIn("exclusiveMinimum", props("extract")["timeout"])
        self.assertEqual(props("research")["max_papers"]["maximum"], 100)
        self.assertEqual(props("research")["max_calls"]["minimum"], 0)
        self.assertEqual(props("research")["max_calls"]["maximum"], 1000)
        self.assertEqual(props("research")["k"]["maximum"], 100)
        self.assertIn("exclusiveMinimum", props("research")["max_seconds"])
        self.assertEqual(
            props("render_citations")["style"]["enum"], ["bibtex", "csl-json"]
        )
        self.assertEqual(props("compare")["claim_ids"]["minItems"], 1)
        request = props("verify_claim")["request"]
        self.assertEqual(
            request["required"],
            ["schema_version", "work_id", "claim", "evidence"],
        )
        self.assertIs(request["additionalProperties"], False)

    def test_no_tool_accepts_a_filesystem_path_or_command(self):
        forbidden = {
            "path",
            "file",
            "file_path",
            "input_path",
            "command",
            "cmd",
            "shell",
            "repo",
            "root",
            "cwd",
            "db",
            "db_path",
            "output",
            "out_path",
        }
        for name in self.mcp.tool_names():
            schema = self.mcp.TOOLS[name].input_schema
            names = {item.lower() for item in _walk_property_names(schema)}
            self.assertFalse(names & forbidden, (name, names & forbidden))

    def test_tool_descriptions_name_error_codes(self):
        for name in self.mcp.tool_names():
            description = self.mcp.TOOLS[name].description
            self.assertIn("error", description.lower(), name)


FIXTURE_WORKS = [
    {
        "title": "Synthetic Alpha Study",
        "year": 2024,
        "aliases": ["arxiv:2401.20001"],
    },
    {
        "title": "Synthetic Beta Study",
        "year": 2024,
        "aliases": ["arxiv:2401.20002"],
    },
]


def _seed_works(db: Path, works: list[dict] | None = None) -> None:
    from arle.db import use_database
    from arle.seed import seed_fixture

    with use_database(str(db)) as connection:
        seed_fixture(
            connection,
            {"schema_version": "1.0", "works": list(works or FIXTURE_WORKS)},
        )


class McpCallToolTests(unittest.TestCase):
    """call_tool envelopes against a real temporary SQLite database."""

    def setUp(self):
        from arle.api import mcp as mcp_api

        self.mcp = mcp_api
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        _seed_works(self.db)

    def call(self, name, arguments=None):
        return self.mcp.call_tool(name, arguments, db_path=str(self.db))

    def assertEnvelope(self, envelope):
        self.assertEqual(
            set(envelope), {"schema_version", "data", "warnings", "errors"}
        )
        self.assertEqual(envelope["schema_version"], "1.0")
        self.assertIsInstance(envelope["warnings"], list)
        self.assertIsInstance(envelope["errors"], list)

    def test_unknown_tool_is_a_structured_error_envelope(self):
        envelope = self.call("not_a_tool", {})
        self.assertEnvelope(envelope)
        self.assertIsNone(envelope["data"])
        self.assertEqual(envelope["errors"][0]["code"], "unknown_tool")
        self.assertIn("search_papers", envelope["errors"][0]["message"])

    def test_search_papers_returns_a_t06_envelope_with_schema_version(self):
        envelope = self.call("search_papers", {"query": "alpha"})
        self.assertEnvelope(envelope)
        self.assertEqual(envelope["errors"], [])
        self.assertEqual(envelope["warnings"], [])
        self.assertEqual(envelope["data"]["query"], "alpha")
        self.assertEqual(envelope["data"]["limit"], 20)
        self.assertEqual(envelope["data"]["total"], 1)
        self.assertEqual(
            envelope["data"]["works"][0]["title"], "Synthetic Alpha Study"
        )
        self.assertEqual(len(envelope["data"]["works"]), 1)
        json.dumps(envelope)

    def test_invalid_arguments_are_structured_errors_in_the_t06_envelope(self):
        cases = [
            ({}, "invalid_query"),
            ({"query": "alpha", "limit": 0}, "invalid_limit"),
            ({"query": "alpha", "limit": "5"}, "invalid_limit"),
            ({"query": 5}, "invalid_query"),
            ({"query": "alpha", "bogus": True}, "invalid_arguments"),
        ]
        for arguments, expected_code in cases:
            with self.subTest(arguments=arguments):
                envelope = self.call("search_papers", arguments)
                self.assertEnvelope(envelope)
                self.assertIsNone(envelope["data"])
                self.assertEqual(envelope["errors"][0]["code"], expected_code)
                self.assertTrue(envelope["errors"][0]["message"])

    def test_whitespace_query_keeps_the_core_invalid_query_error(self):
        envelope = self.call("search_papers", {"query": "   "})
        self.assertEqual(envelope["errors"][0]["code"], "invalid_query")

    def test_non_object_arguments_are_rejected_cleanly(self):
        envelope = self.call("search_papers", ["alpha"])
        self.assertEnvelope(envelope)
        self.assertEqual(envelope["errors"][0]["code"], "invalid_arguments")

    def test_missing_database_configuration_is_a_structured_error(self):
        with mock.patch.dict(os.environ, {"ARLE_DB": ""}, clear=False):
            envelope = self.mcp.call_tool(
                "search_papers", {"query": "alpha"}, db_path=None
            )
        self.assertEnvelope(envelope)
        self.assertEqual(envelope["errors"][0]["code"], "database_not_configured")


DOCUMENT = (
    "<h1>Results</h1>\n"
    "<p>SyntheticLM reaches 75% accuracy on the MiniBench test split under a "
    "1024-token budget.</p>\n"
)
QUESTION = "What accuracy does SyntheticLM report on the MiniBench test split?"


class McpWorkflowTests(unittest.TestCase):
    """Tools that read or persist T14/T15 data in one temporary database."""

    def setUp(self):
        from arle.api import mcp as mcp_api
        from arle.catalog import work_id_for_alias
        from arle.db import use_database
        from arle.document_store import ingest_file

        self.mcp = mcp_api
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self.work_id = work_id_for_alias(FIXTURE_WORKS[0]["aliases"][0])
        _seed_works(self.db, [FIXTURE_WORKS[0]])
        paper = self.tmp / "paper.html"
        paper.write_text(DOCUMENT, encoding="utf-8", newline="")
        with use_database(str(self.db)) as connection:
            ingested = ingest_file(connection, self.work_id, paper)
        self.ingested = ingested.to_dict()
        self.passage = self.ingested["passages"][0]

    def call(self, name, arguments):
        return self.mcp.call_tool(name, arguments, db_path=str(self.db))

    def extract(self):
        envelope = self.call(
            "extract", {"question": QUESTION, "work_id": self.work_id}
        )
        self.assertEqual(envelope["errors"], [])
        return envelope["data"]

    def verification_request(self, claim):
        passage = self.passage
        return {
            "schema_version": "1.0",
            "work_id": self.work_id,
            "claim": claim,
            "evidence": [
                {
                    "evidence_id": passage["passage_id"],
                    "work_id": self.work_id,
                    "version_id": passage["version_id"],
                    "locator": passage["locator"],
                    "content_sha256": passage["content_sha256"],
                    "access_status": "accessible",
                }
            ],
        }

    def verify(self):
        claim = self.extract()["claims"][0]
        request = self.verification_request(claim)
        envelope = self.call("verify_claim", {"request": request})
        self.assertEqual(envelope["errors"], [])
        return envelope["data"]

    def test_search_passages_returns_envelope_hits(self):
        envelope = self.call("search_passages", {"query": "accuracy", "k": 3})
        self.assertEqual(envelope["errors"], [])
        self.assertEqual(envelope["schema_version"], "1.0")
        self.assertEqual(envelope["data"]["query"], "accuracy")
        self.assertEqual(envelope["data"]["k"], 3)
        self.assertGreaterEqual(envelope["data"]["total"], 1)
        hit = envelope["data"]["results"][0]
        self.assertEqual(hit["passage_id"], self.passage["passage_id"])
        self.assertNotIn("text", hit)

    def test_search_passages_rejects_out_of_range_k_with_the_core_code(self):
        envelope = self.call("search_passages", {"query": "accuracy", "k": 101})
        self.assertEqual(envelope["errors"][0]["code"], "invalid_k")
        self.assertIsNone(envelope["data"])

    def test_extract_uses_the_offline_fake_provider_by_default(self):
        envelope = self.call(
            "extract", {"question": QUESTION, "work_id": self.work_id}
        )
        self.assertEqual(envelope["errors"], [])
        data = envelope["data"]
        self.assertEqual(data["provider"], "fake")
        self.assertTrue(data["claims"])
        self.assertEqual(data["claims"][0]["assessment"], "unverified")
        self.assertTrue(data["evidence"])

    def test_extract_budget_exhaustion_is_a_structured_error(self):
        envelope = self.call(
            "extract",
            {"question": QUESTION, "work_id": self.work_id, "max_tokens": 1},
        )
        self.assertIsNone(envelope["data"])
        self.assertEqual(envelope["errors"][0]["code"], "budget_exhausted")

    def test_verify_claim_persists_and_get_evidence_reads_it_back(self):
        data = self.verify()
        self.assertEqual(data["claim"]["assessment"], "insufficient")
        claim_id = data["claim"]["claim_id"]
        evidence_id = self.passage["passage_id"]
        envelope = self.call("get_evidence", {"evidence_id": evidence_id})
        self.assertEqual(envelope["errors"], [])
        self.assertEqual(envelope["data"]["evidence"]["evidence_id"], evidence_id)
        self.assertTrue(
            any(
                relation["claim_id"] == claim_id
                for relation in envelope["data"]["relations"]
            )
        )
        self.assertTrue(envelope["data"]["checks"])

    def test_verify_claim_accepts_an_object_never_a_path(self):
        claim = self.extract()["claims"][0]
        request = self.verification_request(claim)
        self.assertNotIn("input", request)
        envelope = self.call(
            "verify_claim", {"request": {"schema_version": "1.0"}}
        )
        self.assertIsNone(envelope["data"])
        self.assertEqual(
            envelope["errors"][0]["code"], "invalid_verification_request"
        )
        missing_request = self.call(
            "verify_claim", {"input": "verification-request.json"}
        )
        self.assertEqual(
            missing_request["errors"][0]["code"], "invalid_verification_request"
        )

    def test_get_evidence_unknown_id_returns_the_core_error(self):
        envelope = self.call("get_evidence", {"evidence_id": "no-such-evidence"})
        self.assertEqual(envelope["errors"][0]["code"], "evidence_not_found")

    def test_compare_uses_persisted_claims(self):
        data = self.verify()
        claim_id = data["claim"]["claim_id"]
        envelope = self.call(
            "compare",
            {"claim_ids": [claim_id], "question": "Do the claims agree?"},
        )
        self.assertEqual(envelope["errors"], [])
        self.assertIn("matrix", envelope["data"])
        self.assertIn("synthesis", envelope["data"])
        self.assertIn("markdown", envelope["data"])

    def test_compare_unknown_claim_returns_the_core_error(self):
        envelope = self.call(
            "compare", {"claim_ids": ["missing-claim"], "question": "Anything?"}
        )
        self.assertEqual(envelope["errors"][0]["code"], "claim_not_found")

    def test_render_citations_returns_the_citation_export(self):
        envelope = self.call(
            "render_citations", {"work_ids": [self.work_id], "style": "bibtex"}
        )
        self.assertEqual(envelope["errors"], [])
        self.assertEqual(envelope["data"]["style"], "bibtex")
        self.assertEqual(envelope["data"]["total"], 1)
        self.assertEqual(
            envelope["data"]["citations"][0]["work_id"], self.work_id
        )
        self.assertIn("@misc", envelope["data"]["bibtex"])

    def test_render_citations_invalid_style_is_a_structured_error(self):
        envelope = self.call(
            "render_citations", {"work_ids": [self.work_id], "style": "apa"}
        )
        self.assertEqual(envelope["errors"][0]["code"], "invalid_style")

    def test_citation_neighbors_maps_validated_arguments_to_the_core(self):
        from types import SimpleNamespace

        seen = {}

        def fake(openalex_id, **kwargs):
            seen["openalex_id"] = openalex_id
            seen.update(kwargs)
            return SimpleNamespace(
                to_dict=lambda: {
                    "provider": "openalex",
                    "openalex_id": openalex_id,
                    "total": 0,
                    "edges": [],
                }
            )

        with mock.patch(
            "arle.providers.openalex_citations.citation_neighbors",
            side_effect=fake,
        ):
            with mock.patch.dict(os.environ, {"ARLE_DB": ""}, clear=False):
                envelope = self.mcp.call_tool(
                    "citation_neighbors",
                    {
                        "openalex_id": "W2741809807",
                        "direction": "forward",
                        "limit": 2,
                    },
                    db_path=None,
                )
        self.assertEqual(envelope["errors"], [])
        self.assertEqual(envelope["data"]["provider"], "openalex")
        self.assertEqual(
            seen,
            {
                "openalex_id": "W2741809807",
                "direction": "forward",
                "limit": 2,
                "depth": 1,
            },
        )

    def test_citation_neighbors_invalid_direction_is_rejected_before_any_call(self):
        with mock.patch(
            "arle.providers.openalex_citations.citation_neighbors"
        ) as patched:
            envelope = self.call(
                "citation_neighbors",
                {"openalex_id": "W1", "direction": "sideways"},
            )
        patched.assert_not_called()
        self.assertEqual(envelope["errors"][0]["code"], "invalid_direction")

    def test_research_returns_a_versioned_package_and_get_run_round_trips(self):
        envelope = self.call("research", {"question": QUESTION})
        self.assertEqual(envelope["errors"], [])
        package = envelope["data"]
        self.assertEqual(package["schema_version"], "1.0")
        self.assertEqual(package["question"], QUESTION)
        self.assertEqual(package["execution"]["stop_reason"], "insufficient_evidence")
        got = self.call("get_run", {"run_id": package["run_id"]})
        self.assertEqual(got["errors"], [])
        self.assertEqual(got["data"]["run"]["run_id"], package["run_id"])
        self.assertEqual(got["data"]["package"]["run_id"], package["run_id"])
        self.assertTrue(got["data"]["artifacts"])

    def test_research_budget_exhaustion_is_structured_in_the_package(self):
        envelope = self.call("research", {"question": QUESTION, "max_calls": 0})
        self.assertEqual(envelope["errors"], [])
        package = envelope["data"]
        self.assertEqual(package["execution"]["stop_reason"], "budget_exhausted")
        self.assertTrue(package["execution"]["budget_events"])

    def test_research_over_the_parameter_limit_is_a_structured_error(self):
        envelope = self.call("research", {"question": QUESTION, "max_papers": 101})
        self.assertIsNone(envelope["data"])
        self.assertEqual(envelope["errors"][0]["code"], "invalid_max_papers")

    def test_get_run_unknown_id_returns_the_core_error(self):
        envelope = self.call("get_run", {"run_id": "missing-run"})
        self.assertEqual(envelope["errors"][0]["code"], "research_run_not_found")


    def test_default_workflow_does_not_touch_a_socket(self):
        import socket

        def deny(*args, **kwargs):
            raise AssertionError("the default MCP workflow must stay offline")

        with mock.patch.object(socket, "socket", side_effect=deny):
            envelope = self.call("research", {"question": QUESTION})
        self.assertEqual(envelope["errors"], [])
        self.assertEqual(envelope["data"]["execution"]["provider"]["extraction"], "fake")

    def test_huge_json_integer_timeouts_return_structured_invalid_errors(self):
        claim = self.extract()["claims"][0]
        request = self.verification_request(claim)
        huge = 10 ** 400
        cases = [
            (
                "extract",
                {"question": QUESTION, "work_id": self.work_id, "timeout": huge},
                "invalid_timeout",
            ),
            ("verify_claim", {"request": request, "timeout": huge}, "invalid_timeout"),
            ("research", {"question": QUESTION, "max_seconds": huge}, "invalid_max_seconds"),
            ("research", {"question": QUESTION, "call_timeout": huge}, "invalid_timeout"),
        ]
        for name, arguments, code in cases:
            with self.subTest(tool=name, code=code):
                envelope = self.call(name, arguments)
                self.assertEqual(envelope["schema_version"], "1.0")
                self.assertIsNone(envelope["data"])
                self.assertEqual(envelope["errors"][0]["code"], code)


def _run_cli(argv):
    """Run arle.cli.main in-process and capture its UTF-8 stdout envelope."""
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


def _prepare_alpha_database(db: Path) -> str:
    """Seed one Work and ingest the short synthetic alpha document."""
    from arle.catalog import work_id_for_alias
    from arle.db import use_database
    from arle.document_store import ingest_file

    _seed_works(db, [FIXTURE_WORKS[0]])
    work_id = work_id_for_alias(FIXTURE_WORKS[0]["aliases"][0])
    paper = db.parent / "paper.html"
    paper.write_text(DOCUMENT, encoding="utf-8", newline="")
    with use_database(str(db)) as connection:
        ingest_file(connection, work_id, paper)
    return work_id


def _server_environment() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("ARLE_DB", None)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
    return env


class McpCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"

    def test_serve_mcp_is_registered_as_a_cli_command(self):
        from arle.cli import build_parser

        args = build_parser().parse_args(["serve-mcp"])
        self.assertEqual(args.command, "serve-mcp")
        self.assertTrue(callable(args.handler))

    def test_missing_mcp_extra_returns_a_clear_structured_error(self):
        blocked = {
            name: None
            for name in list(sys.modules)
            if name == "mcp" or name.startswith("mcp.")
        }
        with mock.patch.dict(sys.modules, blocked):
            code, envelope, raw = _run_cli(
                ["--db", str(self.db), "serve-mcp"]
            )
        self.assertEqual(code, 1)
        self.assertEqual(envelope["schema_version"], "1.0")
        self.assertIsNone(envelope["data"])
        self.assertEqual(
            envelope["errors"][0]["code"], "mcp_dependency_missing"
        )
        self.assertIn("[mcp]", envelope["errors"][0]["message"])
        self.assertFalse(self.db.exists())


@unittest.skipUnless(HAVE_MCP, "install the optional [mcp] extra to run")
class McpStdioClientTests(unittest.TestCase):
    """Official SDK client coverage plus raw stdio JSON-RPC purity checks."""

    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self.work_id = _prepare_alpha_database(self.db)
        self.server_args = [
            sys.executable,
            "-m",
            "arle",
            "--db",
            str(self.db),
            "serve-mcp",
        ]

    def test_official_client_lists_and_calls_tools(self):
        import asyncio

        asyncio.run(self._official_inmemory_scenario())

    async def _official_inmemory_scenario(self):
        from arle.api import mcp as mcp_api
        from mcp.shared.memory import create_connected_server_and_client_session

        server = mcp_api.create_server(db_path=str(self.db))
        async with create_connected_server_and_client_session(server) as session:
            await self._exercise_client_session(session)

    def test_official_stdio_client_lists_and_calls_tools(self):
        import asyncio

        try:
            asyncio.run(self._official_stdio_scenario())
        except PermissionError as exc:
            # Some confined Windows tokens deny asyncio's Windows overlapped pipe
            # creation.  The raw Popen stdio test below still exercises the real
            # subprocess transport; CI runs this official client path on Linux.
            self.skipTest(f"this Windows host denies asyncio subprocess pipes: {exc}")

    async def _official_stdio_scenario(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(
            command=sys.executable,
            args=self.server_args[1:],
            env=_server_environment(),
            cwd=str(ROOT),
        )
        # anyio.open_process forwards stderr to subprocess, which needs a real
        # OS file descriptor; io.StringIO has no fileno() on Linux.
        errlog_path = self.tmp / "stdio-stderr.log"
        with errlog_path.open("w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    await self._exercise_client_session(session)
        self.assertNotIn("Traceback", errlog_path.read_text(encoding="utf-8"))

    async def _exercise_client_session(self, session):
        listed = await session.list_tools()
        self.assertEqual([tool.name for tool in listed.tools], TOOL_NAMES)
        for tool in listed.tools:
            self.assertEqual(tool.inputSchema["type"], "object")
            self.assertTrue(tool.description)

        search = await session.call_tool(
            "search_papers", {"query": "Synthetic Alpha"}
        )
        self.assertFalse(search.isError)
        self.assertEqual(search.structuredContent["schema_version"], "1.0")
        self.assertEqual(
            json.loads(search.content[0].text)["schema_version"], "1.0"
        )
        self.assertEqual(search.structuredContent["data"]["total"], 1)

        unknown = await session.call_tool("not_a_tool", {})
        self.assertTrue(unknown.isError)
        self.assertEqual(
            unknown.structuredContent["errors"][0]["code"], "unknown_tool"
        )

        invalid = await session.call_tool(
            "search_papers", {"query": "Synthetic Alpha", "limit": 0}
        )
        self.assertTrue(invalid.isError)
        self.assertEqual(
            invalid.structuredContent["errors"][0]["code"], "invalid_limit"
        )

        huge_integer = await session.call_tool(
            "extract",
            {"question": QUESTION, "work_id": self.work_id, "timeout": 10 ** 400},
        )
        self.assertTrue(huge_integer.isError)
        self.assertIsNotNone(huge_integer.structuredContent)
        self.assertEqual(huge_integer.structuredContent["schema_version"], "1.0")
        self.assertEqual(
            huge_integer.structuredContent["errors"][0]["code"], "invalid_timeout"
        )

        research = await session.call_tool("research", {"question": QUESTION})
        self.assertFalse(research.isError)
        package = research.structuredContent["data"]
        self.assertEqual(package["schema_version"], "1.0")
        self.assertEqual(research.structuredContent["schema_version"], "1.0")
        got = await session.call_tool("get_run", {"run_id": package["run_id"]})
        self.assertFalse(got.isError)
        self.assertEqual(
            got.structuredContent["data"]["package"]["run_id"], package["run_id"]
        )

    def test_stdio_stdout_contains_only_jsonrpc_protocol_lines(self):
        import threading

        proc = subprocess.Popen(
            self.server_args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=_server_environment(),
            cwd=str(ROOT),
        )
        seen: list[dict] = []

        def send(message: dict) -> None:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()

        def next_message() -> dict:
            holder: dict[str, str] = {}

            def read_line() -> None:
                assert proc.stdout is not None
                holder["line"] = proc.stdout.readline()

            thread = threading.Thread(target=read_line, daemon=True)
            thread.start()
            thread.join(60)
            self.assertFalse(thread.is_alive(), "timed out waiting for an MCP response")
            line = holder.get("line", "")
            self.assertTrue(line, "server closed stdout before replying")
            message = json.loads(line)
            self.assertEqual(message.get("jsonrpc"), "2.0")
            seen.append(message)
            return message

        def wait_for_id(wanted: int) -> dict:
            for _ in range(20):
                message = next_message()
                if message.get("id") == wanted:
                    return message
            self.fail(f"no JSON-RPC response for id {wanted}")

        try:
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "raw-protocol-test", "version": "0.1.0"},
                    },
                }
            )
            initialized = wait_for_id(1)
            self.assertIn("result", initialized)
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            listed = wait_for_id(2)
            self.assertEqual(len(listed["result"]["tools"]), 10)
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "search_papers",
                        "arguments": {"query": "Synthetic Alpha"},
                    },
                }
            )
            called = wait_for_id(3)
            result = called["result"]
            self.assertFalse(result["isError"])
            self.assertEqual(result["structuredContent"]["schema_version"], "1.0")
            self.assertEqual(result["structuredContent"]["data"]["total"], 1)
            assert proc.stdin is not None
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=30), 0)
            trailing = proc.stdout.read() if proc.stdout else ""
            for line in trailing.splitlines():
                if line.strip():
                    message = json.loads(line)
                    self.assertEqual(message.get("jsonrpc"), "2.0")
                    seen.append(message)
            stderr = proc.stderr.read() if proc.stderr else ""
            self.assertNotIn("Traceback", stderr)
            self.assertTrue(all(item.get("jsonrpc") == "2.0" for item in seen))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
