"""Offline acceptance tests for T18: research question to evidence package.

Every SQLite database, ingested HTML fixture and scripted provider lives in a
temporary directory. Fake providers read the prompt data block but never open
a socket or call a paid model. Repository note and state files are only hashed.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import shutil
import socket
import sqlite3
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
from arle.catalog import work_id_for_alias  # noqa: E402
from arle.errors import ArleError  # noqa: E402
from arle.providers.generation import DATA_END, DATA_START  # noqa: E402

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
SNAPSHOT_KEYS = {
    "snapshot_id",
    "algorithm",
    "works",
    "aliases",
    "document_versions",
    "active_versions",
    "passages",
}
PAPER_KEYS = {
    "work_id",
    "title",
    "year",
    "aliases",
    "repo_paper_id",
    "origin",
    "rank",
    "status",
    "version_id",
    "version_label",
    "source_url",
    "passage_ids",
    "claim_ids",
    "evidence_ids",
    "provenance",
}
CLAIM_KEYS = {
    "claim_id",
    "work_id",
    "source_claim_id",
    "kind",
    "proposition",
    "scope",
    "fields",
    "assessment",
    "reason",
    "evidence_ids",
    "checked_at",
    "provider",
    "model",
    "version",
    "round",
    "relations",
    "checks",
}
SCOPE_KEYS = {"model", "dataset", "split", "metric", "unit", "budget"}
EVIDENCE_KEYS = {
    "evidence_id",
    "work_id",
    "version_id",
    "section",
    "ordinal",
    "locator",
    "content_sha256",
    "access_status",
    "text",
    "checked_at",
    "claim_ids",
}
CITATION_KEYS = {
    "work_id",
    "citekey",
    "origin",
    "source_links",
    "bibtex",
    "csl",
    "claim_ids",
    "evidence_ids",
}
OPEN_QUESTION_KEYS = {
    "open_question_id",
    "code",
    "question",
    "detail",
    "work_ids",
    "claim_ids",
    "evidence_ids",
}
SEARCH_PROTOCOL_KEYS = {
    "protocol_version",
    "local_search",
    "passage_searches",
    "rounds",
    "external",
    "excluded",
}
LOCAL_SEARCH_KEYS = {
    "strategy",
    "query",
    "terms",
    "works_scanned",
    "candidate_count",
    "truncated",
    "candidates",
}
CANDIDATE_KEYS = {
    "rank",
    "work_id",
    "title",
    "catalog_matches",
    "passage_best_score",
}
ROUND_KEYS = {"round", "kind", "query", "k", "work_ids", "trigger"}
PASSAGE_SEARCH_KEYS = {"round", "work_id", "query", "k", "total", "results"}
EXTERNAL_KEYS = {"enabled", "performed", "discover", "citation_neighbors", "errors"}
EXECUTION_KEYS = {
    "stop_reason",
    "stop_detail",
    "budgets",
    "usage",
    "provider",
    "timing",
    "budget_events",
    "provider_errors",
    "artifacts",
    "rounds_used",
    "pending_claims",
}
BUDGET_KEYS = {
    "max_papers",
    "max_calls",
    "max_tokens",
    "max_seconds",
    "k",
    "call_timeout_seconds",
}
USAGE_KEYS = {
    "calls",
    "prompt_tokens",
    "response_tokens",
    "estimated_tokens",
    "evidence_gap_researches",
    "papers_selected",
    "papers_extracted",
    "claims_extracted",
    "claims_verified",
}
EVENT_KEYS = {"code", "message", "stage", "work_id", "claim_id"}
STOP_REASONS = {
    "completed",
    "insufficient_evidence",
    "budget_exhausted",
    "provider_error",
}


def _temporary_directory() -> Path:
    # tempfile.mkdtemp(mode=0o700) creates an ACL a confined Windows token
    # cannot write into; Path.mkdir inherits the writable temp ACL instead.
    path = Path(tempfile.gettempdir()) / ("arle-t18-test-" + uuid.uuid4().hex)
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


def _parse_prompt_data(prompt: str) -> dict:
    start = prompt.find(DATA_START)
    if start < 0:
        raise AssertionError("prompt has no untrusted data block")
    cursor = start + len(DATA_START)
    while cursor < len(prompt) and prompt[cursor].isspace():
        cursor += 1
    data, end = json.JSONDecoder().raw_decode(prompt, cursor)
    if not prompt[end:].lstrip().startswith(DATA_END):
        raise AssertionError("prompt data block is not closed")
    return data


def _syntheticlm_spec(value: int) -> dict:
    return {
        "metric": "accuracy",
        "value": value,
        "unit": "%",
        "scope": {
            "model": "SyntheticLM",
            "dataset": "MiniBench",
            "split": "test",
            "metric": "accuracy",
            "unit": "%",
            "budget": "1024-token budget",
        },
        "metadata": {
            "version": "v1",
            "baseline": "no fine-tuning",
            "task": "QA",
        },
        "proposition": (
            "SyntheticLM reaches %s%% accuracy on the MiniBench test split." % value
        ),
    }


def _tinyplanner_spec() -> dict:
    return {
        "metric": "latency",
        "value": 12,
        "unit": "ms",
        "scope": {
            "model": "TinyPlanner",
            "dataset": "PlanBench",
            "split": "test",
            "metric": "latency",
            "unit": "ms",
            "budget": "4096-token budget",
        },
        "metadata": {
            "version": "v1",
            "baseline": "heuristic",
            "task": "planning",
        },
        "proposition": "TinyPlanner attains 12 ms latency on the PlanBench test split.",
    }


def _full_claim(passage_id: str, spec: dict) -> dict:
    fields = [
        {
            "name": spec["metric"],
            "value": spec["value"],
            "evidence_ids": [passage_id],
            "status": "reported",
        }
    ]
    for name in ("version", "baseline", "task"):
        fields.append(
            {
                "name": name,
                "value": spec["metadata"][name],
                "evidence_ids": [passage_id],
                "status": "reported",
            }
        )
    return {
        "claim_id": "c1",
        "kind": "author_report",
        "proposition": spec["proposition"],
        "scope": dict(spec["scope"]),
        "fields": fields,
        "evidence_ids": [passage_id],
        "assessment": "unverified",
    }


class FixtureExtractionProvider:
    """Scriptable offline extractor keyed by work id in the prompt data block."""

    name = "fixture"

    def __init__(self, specs_by_work):
        self.specs_by_work = dict(specs_by_work)
        self.calls = 0

    def generate_json(self, prompt, schema, limits):
        self.calls += 1
        data = _parse_prompt_data(prompt)
        passage = data["passages"][0]
        spec = self.specs_by_work[data["work_id"]]
        claim = _full_claim(passage["passage_id"], spec)
        return json.dumps({"claims": [claim]}, ensure_ascii=False)


class GapExtractionProvider:
    """First round asks for more evidence; the wider second round uses the 75% passage."""

    name = "fixture"

    def __init__(self, spec):
        self.spec = spec
        self.calls = 0

    def generate_json(self, prompt, schema, limits):
        self.calls += 1
        data = _parse_prompt_data(prompt)
        passages = data["passages"]
        if len(passages) >= 2:
            chosen = next(
                (item for item in passages if "75%" in item["text"]), passages[0]
            )
            claim = _full_claim(chosen["passage_id"], self.spec)
        else:
            passage = passages[0]
            claim = {
                "claim_id": "c1",
                "kind": "author_report",
                "proposition": "SyntheticLM needs stronger accuracy evidence.",
                "scope": {
                    "model": None,
                    "dataset": None,
                    "split": None,
                    "metric": None,
                    "unit": None,
                    "budget": None,
                },
                "fields": [],
                "evidence_ids": [passage["passage_id"]],
                "assessment": "unverified",
            }
        return json.dumps({"claims": [claim]}, ensure_ascii=False)


class FixtureVerifierProvider:
    """Offline verifier returning deterministic relations from the prompt data."""

    name = "fixture-verifier"

    def __init__(self, decide=None):
        self.decide = decide or (lambda claim: "supported")
        self.calls = 0

    def generate_json(self, prompt, schema, limits):
        self.calls += 1
        data = _parse_prompt_data(prompt)
        claim = data["claim"]
        relation = self.decide(claim)
        relations = [
            {
                "evidence_id": item["evidence_id"],
                "relation": relation,
                "reason": "Scripted offline T18 verifier relation: %s." % relation,
            }
            for item in data["evidence"]
        ]
        return json.dumps({"relations": relations}, ensure_ascii=False)


class RaisingExtractionProvider:
    name = "fixture"

    def generate_json(self, prompt, schema, limits):
        raise RuntimeError("synthetic extraction outage")


class RaisingVerificationProvider:
    name = "fixture-verifier"

    def generate_json(self, prompt, schema, limits):
        raise RuntimeError("synthetic verification outage")


class TickingExtractionProvider:
    name = "fixture"

    def __init__(self, inner, now):
        self.inner = inner
        self.now = now

    def generate_json(self, prompt, schema, limits):
        raw = self.inner.generate_json(prompt, schema, limits)
        self.now[0] = 10.0
        return raw


class _Result:
    def __init__(self, payload):
        self.payload = payload

    def to_dict(self):
        return self.payload


def _human_state_digest() -> str:
    digest = hashlib.sha256()
    roots = [ROOT / "notes", ROOT / "artifacts"]
    singles = [
        ROOT / "papers.md",
        ROOT / "inbox.md",
        ROOT / "references" / "library.bib",
    ]
    for base in roots:
        for path in sorted(base.rglob("*")):
            if path.is_file():
                digest.update(str(path.relative_to(ROOT)).encode("utf-8"))
                digest.update(path.read_bytes())
    for path in singles:
        if path.exists():
            digest.update(str(path.relative_to(ROOT)).encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


class ResearchTestBase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self._work_seq = 0

    # --- CLI/envelope helpers -------------------------------------------
    def run_ok(self, *args):
        code, payload, raw = _run_cli(["--db", str(self.db), *args])
        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [], msg=raw.decode("utf-8"))
        return payload

    def run_error(self, *args):
        code, payload, raw = _run_cli(["--db", str(self.db), *args])
        self.assertEqual(code, 1, msg=raw.decode("utf-8"))
        self.assertIsNone(payload["data"])
        self.assertTrue(payload["errors"], msg=raw.decode("utf-8"))
        return payload

    # --- synthetic fixture helpers --------------------------------------
    def seed_work(self, title, aliases=None):
        self._work_seq += 1
        if aliases is None:
            aliases = ["arxiv:2401.18%03d" % self._work_seq]
        fixture_path = self.tmp / ("work-%d.json" % self._work_seq)
        fixture_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "works": [
                        {"title": title, "year": 2024, "aliases": list(aliases)}
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        seeded = self.run_ok("seed-fixture", "--fixture", str(fixture_path))["data"]
        self.assertEqual(seeded["works_inserted"], 1)
        return work_id_for_alias(aliases[0])

    def ingest(self, work_id, paragraphs, *, source_url=None, version_label=None):
        body = "\n".join("<p>%s</p>" % paragraph for paragraph in paragraphs)
        html = "<h1>Results</h1>\n" + body
        path = self.tmp / ("paper-" + uuid.uuid4().hex + ".html")
        path.write_text(html, encoding="utf-8", newline="")
        argv = ["ingest", "--work-id", work_id, "--input", str(path)]
        if source_url is not None:
            argv.extend(["--source-url", source_url])
        if version_label is not None:
            argv.extend(["--version-label", version_label])
        data = self.run_ok(*argv)["data"]
        self.assertEqual(data["created"], True)
        return data

    def seed_main_fixture(self):
        accuracy_text = (
            "SyntheticLM reaches %s%% accuracy on the MiniBench test split under the "
            "1024-token budget with the no fine-tuning baseline for the QA task, "
            "version v1."
        )
        a_id = self.seed_work("SyntheticLM MiniBench Accuracy Study")
        b_id = self.seed_work("SyntheticLM MiniBench Accuracy Replication")
        c_id = self.seed_work("TinyPlanner PlanBench Latency Study")
        a_ingested = self.ingest(
            a_id,
            [accuracy_text % 75],
            source_url="https://example.invalid/syntheticlm-a.html",
            version_label="v1",
        )
        b_ingested = self.ingest(
            b_id,
            [accuracy_text % 62],
            source_url="https://example.invalid/syntheticlm-b.html",
            version_label="v1",
        )
        c_ingested = self.ingest(
            c_id,
            [
                "TinyPlanner attains 12 ms latency on PlanBench under the 4096-token "
                "budget with the heuristic baseline for the planning task, version v1."
            ],
            source_url="https://example.invalid/tinyplanner-c.html",
            version_label="v1",
        )
        specs = {
            a_id: _syntheticlm_spec(75),
            b_id: _syntheticlm_spec(62),
            c_id: _tinyplanner_spec(),
        }
        return {
            "a": a_id,
            "b": b_id,
            "c": c_id,
            "specs": specs,
            "versions": {
                a_id: a_ingested["version"]["version_id"],
                b_id: b_ingested["version"]["version_id"],
                c_id: c_ingested["version"]["version_id"],
            },
            "passages": {
                a_id: a_ingested["passages"][0]["passage_id"],
                b_id: b_ingested["passages"][0]["passage_id"],
                c_id: c_ingested["passages"][0]["passage_id"],
            },
        }

    def research_cli(self, question, provider=None, verifier=None, extra=()):
        argv = [
            "--db",
            str(self.db),
            "research",
            "--question",
            question,
            *extra,
        ]
        with contextlib.ExitStack() as stack:
            if provider is not None:
                stack.enter_context(
                    mock.patch(
                        "arle.commands.research.build_provider",
                        return_value=provider,
                    )
                )
            if verifier is not None:
                stack.enter_context(
                    mock.patch(
                        "arle.commands.research.build_verifier_provider",
                        return_value=verifier,
                    )
                )
            code, payload, raw = _run_cli(argv)
        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [], msg=raw.decode("utf-8"))
        return payload

    # --- stable package contract ----------------------------------------
    def assert_package_schema(self, package):
        self.assertEqual(list(package), PACKAGE_KEYS)
        self.assertEqual(package["schema_version"], "1.0")
        self.assertIsInstance(package["run_id"], str)
        uuid.UUID(package["run_id"])
        self.assertIsInstance(package["question"], str)
        self.assertTrue(package["question"].strip())

        snapshot = package["corpus_snapshot"]
        self.assertEqual(set(snapshot), SNAPSHOT_KEYS)
        self.assertEqual(snapshot["algorithm"], "sha256")
        self.assertEqual(len(snapshot["snapshot_id"]), 64)

        self.assertIsInstance(package["papers"], list)
        for paper in package["papers"]:
            self.assertEqual(set(paper), PAPER_KEYS)
            self.assertIn(paper["origin"], {"local_search", "external_discovery"})
            self.assertIsInstance(paper["provenance"], dict)

        self.assertIsInstance(package["claims"], list)
        for claim in package["claims"]:
            self.assertEqual(set(claim), CLAIM_KEYS)
            self.assertEqual(set(claim["scope"]), SCOPE_KEYS)
            self.assertIn(
                claim["assessment"],
                {"supported", "contradicted", "mixed", "insufficient", "unverified"},
            )
            for relation in claim["relations"]:
                self.assertEqual(
                    set(relation), {"evidence_id", "relation", "reason"}
                )
            self.assertIsInstance(claim["checks"], list)
            self.assertIsInstance(claim["round"], int)

        self.assertIsInstance(package["evidence"], list)
        for evidence in package["evidence"]:
            self.assertEqual(set(evidence), EVIDENCE_KEYS)
            self.assertEqual(len(evidence["content_sha256"]), 64)
            self.assertEqual(evidence["access_status"], "accessible")
            self.assertIsInstance(evidence["claim_ids"], list)

        self.assertTrue(
            package["comparisons"] is None or isinstance(package["comparisons"], dict)
        )
        if package["comparisons"] is not None:
            self.assertEqual(
                package["comparisons"].get("contract_version"), "arle-compare-v1"
            )

        self.assertIsInstance(package["citations"], list)
        for citation in package["citations"]:
            self.assertEqual(set(citation), CITATION_KEYS)
            self.assertIsInstance(citation["source_links"], list)
            self.assertIsInstance(citation["csl"], dict)
            self.assertEqual(citation["csl"]["id"], citation["citekey"])

        self.assertIsInstance(package["open_questions"], list)
        for item in package["open_questions"]:
            self.assertEqual(set(item), OPEN_QUESTION_KEYS)
            for key in ("work_ids", "claim_ids", "evidence_ids"):
                self.assertIsInstance(item[key], list)

        protocol = package["search_protocol"]
        self.assertEqual(set(protocol), SEARCH_PROTOCOL_KEYS)
        self.assertEqual(set(protocol["local_search"]), LOCAL_SEARCH_KEYS)
        for candidate in protocol["local_search"]["candidates"]:
            self.assertEqual(set(candidate), CANDIDATE_KEYS)
        for round_item in protocol["rounds"]:
            self.assertEqual(set(round_item), ROUND_KEYS)
        for search in protocol["passage_searches"]:
            self.assertEqual(set(search), PASSAGE_SEARCH_KEYS)
            for hit in search["results"]:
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
        self.assertEqual(set(protocol["external"]), EXTERNAL_KEYS)
        for excluded in protocol["excluded"]:
            self.assertEqual(set(excluded), {"work_id", "reason"})

        execution = package["execution"]
        self.assertEqual(set(execution), EXECUTION_KEYS)
        self.assertIn(execution["stop_reason"], STOP_REASONS)
        self.assertEqual(set(execution["budgets"]), BUDGET_KEYS)
        self.assertEqual(set(execution["usage"]), USAGE_KEYS)
        self.assertEqual(
            execution["usage"]["estimated_tokens"],
            execution["usage"]["prompt_tokens"]
            + execution["usage"]["response_tokens"],
        )
        self.assertEqual(
            set(execution["provider"]),
            {"extraction", "verifier", "extraction_model", "verifier_model"},
        )
        self.assertEqual(
            set(execution["timing"]), {"started_at", "finished_at", "elapsed_ms"}
        )
        for event in execution["budget_events"]:
            self.assertEqual(set(event), EVENT_KEYS)
        for error in execution["provider_errors"]:
            self.assertEqual(set(error), EVENT_KEYS)
        for artifact in execution["artifacts"]:
            self.assertEqual(set(artifact), {"artifact_id", "ordinal", "kind"})
        for pending in execution["pending_claims"]:
            self.assertEqual(
                set(pending),
                {
                    "work_id",
                    "round",
                    "claim_id",
                    "kind",
                    "proposition",
                    "scope",
                    "fields",
                    "evidence_ids",
                },
            )
        self.assertEqual(execution["rounds_used"], len(protocol["rounds"]))
        json.dumps(package, ensure_ascii=False)


class ResearchContractTests(ResearchTestBase):
    def test_research_and_get_run_commands_are_discovered(self):
        parser = arle_cli.build_parser()
        subparsers = [
            action
            for action in parser._actions
            if isinstance(action, argparse._SubParsersAction)
        ]
        self.assertEqual(len(subparsers), 1)
        self.assertIn("research", subparsers[0].choices)
        self.assertIn("get-research-run", subparsers[0].choices)
        args = parser.parse_args(
            [
                "--db",
                str(self.db),
                "research",
                "--question",
                "Which fixture question?",
                "--max-papers",
                "5",
                "--max-calls",
                "8",
            ]
        )
        self.assertEqual(args.command, "research")
        self.assertEqual(args.max_papers, 5)
        self.assertEqual(args.max_calls, 8)
        self.assertFalse(args.external)
        self.assertEqual(args.provider, "fake")

    def test_blank_question_is_invalid_question(self):
        for question in ("", "   \t "):
            with self.subTest(question=question):
                payload = self.run_error("research", "--question", question)
                self.assertEqual(payload["errors"][0]["code"], "invalid_question")

    def test_invalid_budget_values_have_stable_error_codes(self):
        cases = [
            ("--max-papers", "0", "invalid_max_papers"),
            ("--max-calls", "-1", "invalid_max_calls"),
            ("--max-tokens", "0", "invalid_max_tokens"),
            ("--max-seconds", "0", "invalid_max_seconds"),
            ("--k", "0", "invalid_k"),
            ("--call-timeout", "0", "invalid_timeout"),
        ]
        for option, value, code in cases:
            with self.subTest(option=option):
                payload = self.run_error(
                    "research",
                    "--question",
                    "What evidence answers this question?",
                    option,
                    value,
                )
                self.assertEqual(payload["errors"][0]["code"], code)

    def test_unknown_question_returns_explicit_insufficient_evidence_gap(self):
        self.seed_work("Unrelated Gardening Survey")
        payload = self.research_cli(
            "What is the airspeed velocity of an unladen swallow?",
            extra=("--max-papers", "5", "--max-calls", "8"),
        )
        package = payload["data"]
        self.assert_package_schema(package)
        self.assertEqual(package["execution"]["stop_reason"], "insufficient_evidence")
        self.assertEqual(package["papers"], [])
        self.assertEqual(package["claims"], [])
        self.assertEqual(package["evidence"], [])
        self.assertIsNone(package["comparisons"])
        self.assertEqual(package["citations"], [])
        self.assertEqual(package["search_protocol"]["local_search"]["candidate_count"], 0)
        self.assertEqual(package["execution"]["usage"]["calls"], 0)
        self.assertEqual(package["execution"]["usage"]["papers_selected"], 0)
        codes = [item["code"] for item in package["open_questions"]]
        self.assertIn("no_local_candidates", codes)
        self.assertTrue(package["open_questions"])
        self.assertEqual(len(package["search_protocol"]["rounds"]), 1)
        self.assertEqual(package["search_protocol"]["rounds"][0]["work_ids"], [])

    def test_migration_ledger_includes_0022_research_and_run_tables(self):
        self.research_cli("What is an unrelated question?", extra=("--max-calls", "0"))
        connection = sqlite3.connect(str(self.db))
        try:
            versions = [
                row[0]
                for row in connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
            self.assertEqual(
                versions, ["0001", "0010", "0011", "0020", "0021", "0022", "0023"]
            )
            names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'index')"
                )
            }
            self.assertTrue(
                {"research_runs", "research_artifacts"} <= names
            )
            ledger = dict(
                connection.execute(
                    "SELECT version, name FROM schema_migrations"
                ).fetchall()
            )
            self.assertEqual(ledger["0022"], "0022_research")
        finally:
            connection.close()

    def test_get_research_run_rejects_unknown_run_id(self):
        payload = self.run_error("get-research-run", "--run-id", "missing-run")
        self.assertEqual(payload["errors"][0]["code"], "research_run_not_found")


class ResearchFullFlowTests(ResearchTestBase):
    QUESTION_ONE = "What accuracy does SyntheticLM report on the MiniBench test split?"
    QUESTION_TWO = "What latency does TinyPlanner attain on PlanBench?"

    def test_two_fixture_questions_complete_the_end_to_end_flow(self):
        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        args = ("--max-papers", "5", "--max-calls", "8", "--k", "1")

        first = self.research_cli(self.QUESTION_ONE, provider, verifier, args)["data"]
        self.assert_package_schema(first)
        execution = first["execution"]
        self.assertEqual(execution["stop_reason"], "completed")
        self.assertIsNone(execution["stop_detail"])
        self.assertEqual(execution["usage"]["calls"], 4)
        self.assertEqual(execution["usage"]["claims_extracted"], 2)
        self.assertEqual(execution["usage"]["claims_verified"], 2)
        self.assertEqual(execution["usage"]["papers_selected"], 2)
        self.assertEqual(execution["usage"]["papers_extracted"], 2)
        self.assertEqual(execution["usage"]["evidence_gap_researches"], 0)
        self.assertEqual(execution["rounds_used"], 1)
        self.assertEqual(execution["budget_events"], [])
        self.assertEqual(execution["provider_errors"], [])
        self.assertEqual(execution["pending_claims"], [])
        self.assertEqual(execution["budgets"]["max_calls"], 8)
        self.assertEqual(execution["budgets"]["max_papers"], 5)
        self.assertEqual(execution["budgets"]["k"], 1)
        self.assertGreater(execution["usage"]["estimated_tokens"], 0)

        self.assertEqual({paper["work_id"] for paper in first["papers"]}, {fixture["a"], fixture["b"]})
        for paper in first["papers"]:
            self.assertEqual(paper["origin"], "local_search")
            self.assertEqual(paper["status"], "claims_persisted")
            self.assertEqual(paper["version_id"], fixture["versions"][paper["work_id"]])
            self.assertEqual(paper["version_label"], "v1")
            self.assertEqual(paper["passage_ids"], [fixture["passages"][paper["work_id"]]])
            self.assertEqual(len(paper["claim_ids"]), 1)

        self.assertEqual(len(first["claims"]), 2)
        self.assertEqual({claim["work_id"] for claim in first["claims"]}, {fixture["a"], fixture["b"]})
        for claim in first["claims"]:
            self.assertEqual(claim["assessment"], "supported")
            self.assertEqual(claim["round"], 1)
            self.assertEqual(len(claim["relations"]), 1)
            self.assertEqual(claim["relations"][0]["relation"], "supported")
            self.assertTrue(claim["checks"])
            self.assertTrue(all(check["ok"] for check in claim["checks"]))
            self.assertEqual(claim["provider"], "fixture-verifier")

        self.assertEqual(len(first["evidence"]), 2)
        evidence_by_id = {item["evidence_id"]: item for item in first["evidence"]}
        self.assertEqual(
            set(evidence_by_id),
            {fixture["passages"][fixture["a"]], fixture["passages"][fixture["b"]]},
        )
        for item in first["evidence"]:
            self.assertIn(item["evidence_id"], {claim["evidence_ids"][0] for claim in first["claims"]})
            self.assertTrue(item["text"])
            self.assertEqual(len(item["claim_ids"]), 1)

        comparison = first["comparisons"]
        self.assertIsNotNone(comparison)
        self.assertEqual(comparison["contract_version"], "arle-compare-v1")
        self.assertEqual(len(comparison["comparisons"]), 1)
        pair = comparison["comparisons"][0]
        self.assertTrue(pair["comparable"])
        self.assertTrue(pair["conflict"])
        self.assertEqual(len(comparison["conflicts"]), 1)
        self.assertEqual(comparison["synthesis"]["status"], "conditional_conflict")
        self.assertEqual(
            {row["value"] for row in comparison["matrix"]["rows"]},
            {75, 62},
        )

        self.assertEqual(len(first["citations"]), 2)
        claim_by_work = {claim["work_id"]: claim for claim in first["claims"]}
        for citation in first["citations"]:
            work_id = citation["work_id"]
            claim = claim_by_work[work_id]
            self.assertEqual(citation["origin"], "external")
            self.assertEqual(citation["claim_ids"], [claim["claim_id"]])
            self.assertEqual(citation["evidence_ids"], claim["evidence_ids"])
            self.assertIn(citation["citekey"], citation["bibtex"])
            self.assertEqual(citation["csl"]["id"], citation["citekey"])
            self.assertEqual(len(citation["source_links"]), 1)
            link = citation["source_links"][0]
            self.assertEqual(link["version_id"], fixture["versions"][work_id])
            self.assertEqual(link["version"], "v1")
            self.assertTrue(link["url"].startswith("https://example.invalid/"))
        traceable_claim_ids = {claim["claim_id"] for claim in first["claims"]}
        traceable_evidence_ids = {item["evidence_id"] for item in first["evidence"]}
        for citation in first["citations"]:
            self.assertTrue(set(citation["claim_ids"]) <= traceable_claim_ids)
            self.assertTrue(set(citation["evidence_ids"]) <= traceable_evidence_ids)

        codes = [item["code"] for item in first["open_questions"]]
        self.assertIn("unresolved_conflict", codes)

        protocol = first["search_protocol"]
        self.assertEqual(protocol["protocol_version"], "arle-research-v1")
        self.assertEqual(protocol["rounds"][0]["kind"], "initial")
        self.assertEqual(protocol["rounds"][0]["query"], self.QUESTION_ONE)
        self.assertEqual(protocol["local_search"]["candidate_count"], 2)
        self.assertFalse(protocol["local_search"]["truncated"])
        self.assertEqual(len(protocol["passage_searches"]), 2)
        self.assertFalse(protocol["external"]["enabled"])
        self.assertFalse(protocol["external"]["performed"])
        self.assertIsNone(protocol["external"]["discover"])
        self.assertEqual(protocol["external"]["citation_neighbors"], [])
        self.assertEqual(protocol["excluded"], [])

        run_id = first["run_id"]
        loaded = self.run_ok("get-research-run", "--run-id", run_id)["data"]
        self.assertEqual(loaded["package"], first)
        self.assertEqual(loaded["run"]["run_id"], run_id)
        self.assertEqual(loaded["run"]["stop_reason"], "completed")
        self.assertEqual(loaded["run"]["question"], self.QUESTION_ONE)
        kinds = [item["kind"] for item in loaded["artifacts"]]
        self.assertEqual(
            kinds,
            [
                "evidence_package",
                "comparison",
                "citations_bibtex",
                "citations_csl_json",
            ],
        )
        for item in loaded["artifacts"]:
            self.assertEqual(len(item["content_sha256"]), 64)
            self.assertIsInstance(item["content"], dict)
        self.assertEqual(loaded["artifacts"][0]["content"], first)

        second = self.research_cli(self.QUESTION_TWO, provider, verifier, args)["data"]
        self.assert_package_schema(second)
        self.assertNotEqual(second["run_id"], first["run_id"])
        self.assertEqual(second["execution"]["stop_reason"], "completed")
        self.assertEqual(second["execution"]["usage"]["calls"], 2)
        self.assertEqual(
            {paper["work_id"] for paper in second["papers"]}, {fixture["c"]}
        )
        self.assertEqual(len(second["claims"]), 1)
        self.assertEqual(second["claims"][0]["work_id"], fixture["c"])
        self.assertEqual(second["claims"][0]["assessment"], "supported")
        self.assertIsNotNone(second["comparisons"])
        self.assertEqual(second["comparisons"]["conflicts"], [])
        self.assertEqual(second["comparisons"]["comparisons"], [])
        self.assertEqual(
            second["comparisons"]["synthesis"]["status"], "no_comparable_claims"
        )
        self.assertEqual(len(second["citations"]), 1)
        self.assertEqual(second["citations"][0]["work_id"], fixture["c"])
        self.assertIn(
            "comparison_gap",
            [item["code"] for item in second["open_questions"]],
        )
        self.assertEqual(second["search_protocol"]["local_search"]["candidate_count"], 1)
        connection = sqlite3.connect(str(self.db))
        try:
            count = connection.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0]
            self.assertEqual(count, 2)
        finally:
            connection.close()

    def test_max_calls_budget_exhaustion_returns_partial_results(self):
        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        payload = self.research_cli(
            self.QUESTION_ONE,
            provider,
            verifier,
            ("--max-papers", "5", "--max-calls", "2", "--k", "1"),
        )
        package = payload["data"]
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "budget_exhausted")
        self.assertEqual(execution["usage"]["calls"], 2)
        self.assertEqual(execution["usage"]["claims_verified"], 1)
        self.assertEqual(len(package["claims"]), 1)
        self.assertEqual(package["claims"][0]["assessment"], "supported")
        self.assertEqual(len(package["evidence"]), 1)
        self.assertIsNotNone(package["comparisons"])
        self.assertEqual(len(package["comparisons"]["matrix"]["rows"]), 1)
        self.assertEqual(len(package["citations"]), 1)
        self.assertEqual(
            [event["code"] for event in execution["budget_events"]], ["max_calls"]
        )
        self.assertTrue(
            any(item["code"] == "budget_exhausted" for item in package["open_questions"])
        )
        self.assertEqual(
            {paper["status"] for paper in package["papers"]},
            {"claims_persisted", "not_processed"},
        )
        self.assertEqual(package["search_protocol"]["rounds"][0]["kind"], "initial")

    def test_budget_exhaustion_before_verification_keeps_the_pending_claim(self):
        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        payload = self.research_cli(
            self.QUESTION_ONE,
            provider,
            verifier,
            ("--max-papers", "5", "--max-calls", "1", "--k", "1"),
        )
        package = payload["data"]
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "budget_exhausted")
        self.assertEqual(execution["usage"]["calls"], 1)
        self.assertEqual(execution["usage"]["claims_extracted"], 1)
        self.assertEqual(execution["usage"]["claims_verified"], 0)
        self.assertEqual(package["claims"], [])
        self.assertEqual(package["evidence"], [])
        self.assertIsNone(package["comparisons"])
        self.assertEqual(package["citations"], [])
        self.assertEqual(len(execution["pending_claims"]), 1)
        pending = execution["pending_claims"][0]
        self.assertIn(pending["work_id"], {fixture["a"], fixture["b"]})
        self.assertEqual(pending["round"], 1)
        self.assertEqual(execution["budget_events"][0]["code"], "max_calls")
        self.assertIn("claims_pending", {paper["status"] for paper in package["papers"]})

    def test_max_tokens_budget_stops_before_the_provider_call(self):
        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        package = self.research_cli(
            self.QUESTION_ONE,
            provider,
            verifier,
            ("--max-papers", "5", "--max-calls", "8", "--max-tokens", "1", "--k", "1"),
        )["data"]
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "budget_exhausted")
        self.assertEqual(execution["usage"]["calls"], 0)
        self.assertEqual(package["claims"], [])
        self.assertEqual(execution["budget_events"][0]["code"], "max_tokens")
        self.assertEqual(provider.calls, 0)
        self.assertEqual(verifier.calls, 0)

    def test_max_papers_budget_truncates_and_marks_budget_exhausted(self):
        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        package = self.research_cli(
            self.QUESTION_ONE,
            provider,
            verifier,
            ("--max-papers", "1", "--max-calls", "8", "--k", "1"),
        )["data"]
        self.assert_package_schema(package)
        local = package["search_protocol"]["local_search"]
        self.assertEqual(local["candidate_count"], 2)
        self.assertTrue(local["truncated"])
        self.assertEqual(len(package["papers"]), 1)
        self.assertEqual(len(package["search_protocol"]["excluded"]), 1)
        self.assertEqual(package["search_protocol"]["excluded"][0]["reason"], "max_papers")
        self.assertEqual(package["execution"]["stop_reason"], "budget_exhausted")
        self.assertEqual(package["execution"]["budget_events"][0]["code"], "max_papers")
        self.assertEqual(package["execution"]["usage"]["papers_selected"], 1)
        self.assertEqual(len(package["claims"]), 1)

    def test_time_budget_exhaustion_is_measured_with_the_injected_clock(self):
        from arle.db import use_database
        from arle.research import ResearchLimits, run_research

        fixture = self.seed_main_fixture()
        now = [0.0]
        provider = TickingExtractionProvider(
            FixtureExtractionProvider(fixture["specs"]), now
        )
        verifier = FixtureVerifierProvider()
        with use_database(str(self.db)) as connection:
            outcome = run_research(
                connection,
                self.QUESTION_ONE,
                limits=ResearchLimits(
                    max_papers=5,
                    max_calls=8,
                    max_tokens=65536,
                    max_seconds=1.0,
                    k=1,
                    call_timeout_seconds=30.0,
                ),
                extraction_provider=provider,
                verification_provider=verifier,
                clock=lambda: now[0],
            )
        package = outcome.package
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "budget_exhausted")
        self.assertEqual(execution["usage"]["calls"], 1)
        self.assertEqual(package["claims"], [])
        self.assertEqual(len(execution["pending_claims"]), 1)
        self.assertEqual(execution["budget_events"][0]["code"], "max_seconds")
        self.assertEqual(verifier.calls, 0)

    def test_extraction_provider_error_is_a_stop_reason_not_an_envelope_failure(self):
        self.seed_main_fixture()
        package = self.research_cli(
            self.QUESTION_ONE,
            RaisingExtractionProvider(),
            FixtureVerifierProvider(),
            ("--max-papers", "5", "--max-calls", "8", "--k", "1"),
        )["data"]
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "provider_error")
        self.assertEqual(len(execution["provider_errors"]), 1)
        error = execution["provider_errors"][0]
        self.assertEqual(error["code"], "provider_error")
        self.assertEqual(error["stage"], "extract")
        self.assertIn("synthetic extraction outage", error["message"])
        self.assertEqual(execution["usage"]["calls"], 1)
        self.assertEqual(package["claims"], [])
        self.assertEqual(package["evidence"], [])
        self.assertIsNone(package["comparisons"])
        self.assertEqual(package["citations"], [])
        self.assertIn(
            "provider_error",
            [item["code"] for item in package["open_questions"]],
        )
        self.assertIn("provider_error", {paper["status"] for paper in package["papers"]})

    def test_verification_provider_error_is_recorded_and_claim_stays_unverified(self):
        fixture = self.seed_main_fixture()
        package = self.research_cli(
            self.QUESTION_ONE,
            FixtureExtractionProvider(fixture["specs"]),
            RaisingVerificationProvider(),
            ("--max-papers", "5", "--max-calls", "8", "--k", "1"),
        )["data"]
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "provider_error")
        self.assertEqual(execution["provider_errors"][0]["stage"], "verify")
        self.assertEqual(execution["provider_errors"][0]["code"], "provider_error")
        self.assertEqual(len(package["claims"]), 1)
        self.assertEqual(package["claims"][0]["assessment"], "unverified")
        self.assertEqual(len(package["evidence"]), 1)
        self.assertIn(
            "provider_error",
            [item["code"] for item in package["open_questions"]],
        )


class ResearchGapAndOfflineTests(ResearchTestBase):
    GAP_QUESTION = "What does the SyntheticLM report say about accuracy?"

    def seed_gap_fixture(self):
        work_id = self.seed_work("SyntheticLM Report Quality Study")
        ingested = self.ingest(
            work_id,
            [
                "SyntheticLM report quality note: SyntheticLM report quality needs "
                "stronger evidence for its accuracy claim.",
                "SyntheticLM attains 75% accuracy on the MiniBench test split under "
                "the 1024-token budget with the no fine-tuning baseline for the QA "
                "task, version v1.",
            ],
            source_url="https://example.invalid/syntheticlm-gap.html",
            version_label="v1",
        )
        return work_id, ingested

    def test_evidence_gap_triggers_one_wider_research_round_and_recovers_support(self):
        work_id, _ = self.seed_gap_fixture()
        provider = GapExtractionProvider(_syntheticlm_spec(75))
        verifier = FixtureVerifierProvider(
            lambda claim: "supported"
            if "75%" in claim["proposition"]
            else "insufficient"
        )
        package = self.research_cli(
            self.GAP_QUESTION,
            provider,
            verifier,
            ("--max-papers", "5", "--max-calls", "8", "--k", "1"),
        )["data"]
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "completed")
        self.assertEqual(execution["usage"]["calls"], 4)
        self.assertEqual(execution["usage"]["evidence_gap_researches"], 1)
        self.assertEqual(execution["rounds_used"], 2)

        rounds = package["search_protocol"]["rounds"]
        self.assertEqual(len(rounds), 2)
        self.assertEqual(rounds[0]["kind"], "initial")
        self.assertEqual(rounds[0]["k"], 1)
        self.assertEqual(rounds[1]["kind"], "evidence_gap_research")
        self.assertEqual(rounds[1]["k"], 2)
        self.assertIn(self.GAP_QUESTION, rounds[1]["query"])
        self.assertEqual(rounds[1]["trigger"], "no_substantive_evidence")
        self.assertEqual(rounds[1]["work_ids"], [work_id])
        self.assertEqual(
            [item["round"] for item in package["search_protocol"]["passage_searches"]],
            [1, 2],
        )

        assessments = {claim["assessment"] for claim in package["claims"]}
        self.assertEqual(assessments, {"insufficient", "supported"})
        supported = [
            claim for claim in package["claims"] if claim["assessment"] == "supported"
        ]
        insufficient = [
            claim for claim in package["claims"] if claim["assessment"] == "insufficient"
        ]
        self.assertEqual(len(supported), 1)
        self.assertEqual(len(insufficient), 1)
        self.assertEqual(supported[0]["round"], 2)
        self.assertEqual(insufficient[0]["round"], 1)
        self.assertTrue(
            any(item["text"].find("75%") >= 0 for item in package["evidence"])
        )

    def test_gap_research_is_not_repeated_when_evidence_is_still_insufficient(self):
        self.seed_gap_fixture()
        provider = GapExtractionProvider(_syntheticlm_spec(75))
        verifier = FixtureVerifierProvider(lambda claim: "insufficient")
        package = self.research_cli(
            self.GAP_QUESTION,
            provider,
            verifier,
            ("--max-papers", "5", "--max-calls", "8", "--k", "1"),
        )["data"]
        self.assert_package_schema(package)
        self.assertEqual(package["execution"]["stop_reason"], "insufficient_evidence")
        self.assertEqual(package["execution"]["usage"]["evidence_gap_researches"], 1)
        self.assertEqual(package["execution"]["rounds_used"], 2)
        self.assertEqual(len(package["search_protocol"]["rounds"]), 2)
        self.assertEqual(package["execution"]["usage"]["calls"], 4)
        self.assertTrue(package["claims"])
        self.assertTrue(
            all(claim["assessment"] == "insufficient" for claim in package["claims"])
        )
        self.assertIn(
            "claim_insufficient_evidence",
            [item["code"] for item in package["open_questions"]],
        )

    def test_default_fake_provider_is_offline_and_human_state_is_unchanged(self):
        work_id = self.seed_work("SyntheticLM MiniBench Accuracy Study")
        self.ingest(
            work_id,
            [
                "SyntheticLM reports 75% accuracy on the MiniBench test split under "
                "the 1024-token budget."
            ],
            source_url="https://example.invalid/syntheticlm-offline.html",
            version_label="v1",
        )
        before = _human_state_digest()
        with mock.patch.object(
            socket.socket,
            "connect",
            side_effect=AssertionError("network is forbidden in T18 tests"),
        ), mock.patch(
            "arle.research.discover_works",
            side_effect=AssertionError("discovery must be opt-in"),
        ), mock.patch(
            "arle.research.citation_neighbors",
            side_effect=AssertionError("citation lookup must be opt-in"),
        ):
            package = self.research_cli(
                "What accuracy does SyntheticLM report?",
                extra=("--max-papers", "5", "--max-calls", "8", "--k", "1"),
            )["data"]
        after = _human_state_digest()
        self.assertEqual(before, after)
        self.assert_package_schema(package)
        execution = package["execution"]
        self.assertEqual(execution["stop_reason"], "insufficient_evidence")
        self.assertEqual(execution["provider"]["extraction"], "fake")
        self.assertEqual(execution["provider"]["verifier"], "fake")
        self.assertTrue(package["claims"])
        self.assertTrue(
            all(claim["assessment"] == "insufficient" for claim in package["claims"])
        )
        self.assertEqual(execution["usage"]["evidence_gap_researches"], 1)
        self.assertEqual(len(package["search_protocol"]["rounds"]), 2)
        self.assertTrue(package["open_questions"])
        self.assertEqual(len(package["citations"]), 1)
        self.assertEqual(package["citations"][0]["work_id"], work_id)

    def test_external_discovery_and_citation_are_opt_in_and_auditable(self):
        work_id = self.seed_work(
            "SyntheticLM MiniBench Accuracy Study",
            aliases=["arxiv:2401.18901", "openalex:W2741809807"],
        )
        self.ingest(
            work_id,
            [
                "SyntheticLM reaches 75% accuracy on the MiniBench test split under "
                "the 1024-token budget with the no fine-tuning baseline for the QA "
                "task, version v1."
            ],
            source_url="https://example.invalid/syntheticlm-external.html",
            version_label="v1",
        )
        discover_payload = {
            "provider": "openalex",
            "query": ResearchFullFlowTests.QUESTION_ONE,
            "limit": 5,
            "filter": None,
            "retrieved_at": "2026-01-01T00:00:00Z",
            "total": 1,
            "upstream_total": 1,
            "candidates": [
                {
                    "source": "openalex",
                    "source_id": "https://openalex.org/W9999999999",
                    "title": "Discovered SyntheticLM Followup",
                    "year": 2025,
                    "doi": None,
                    "openalex_id": "W9999999999",
                    "oa_url": None,
                    "query": ResearchFullFlowTests.QUESTION_ONE,
                    "retrieved_at": "2026-01-01T00:00:00Z",
                }
            ],
        }
        citation_payload = {
            "provider": "openalex",
            "openalex_id": "W2741809807",
            "direction": "both",
            "depth": 1,
            "limit": 1,
            "retrieved_at": "2026-01-01T00:00:00Z",
            "total": 0,
            "truncated": False,
            "edges": [],
        }
        calls = {"discover": [], "citation": []}

        def fake_discover(query, **kwargs):
            calls["discover"].append((query, kwargs))
            return _Result(discover_payload)

        def fake_citations(openalex_id, **kwargs):
            calls["citation"].append((openalex_id, kwargs))
            return _Result(citation_payload)

        provider = FixtureExtractionProvider({work_id: _syntheticlm_spec(75)})
        verifier = FixtureVerifierProvider()
        with mock.patch("arle.research.discover_works", side_effect=fake_discover), mock.patch(
            "arle.research.citation_neighbors", side_effect=fake_citations
        ):
            package = self.research_cli(
                ResearchFullFlowTests.QUESTION_ONE,
                provider,
                verifier,
                ("--external", "--max-papers", "5", "--max-calls", "8", "--k", "1"),
            )["data"]
        self.assert_package_schema(package)
        self.assertEqual(package["execution"]["stop_reason"], "completed")
        self.assertEqual(len(calls["discover"]), 1)
        self.assertEqual(calls["discover"][0][0], ResearchFullFlowTests.QUESTION_ONE)
        self.assertEqual(len(calls["citation"]), 1)
        self.assertIn("W2741809807", calls["citation"][0][0])
        external = package["search_protocol"]["external"]
        self.assertTrue(external["enabled"])
        self.assertTrue(external["performed"])
        self.assertEqual(external["errors"], [])
        self.assertEqual(external["discover"], discover_payload)
        self.assertEqual(external["citation_neighbors"], [citation_payload])
        external_papers = [
            paper for paper in package["papers"] if paper["origin"] == "external_discovery"
        ]
        self.assertEqual(len(external_papers), 1)
        self.assertEqual(external_papers[0]["work_id"], None)
        self.assertEqual(external_papers[0]["status"], "external_candidate")
        self.assertEqual(external_papers[0]["title"], "Discovered SyntheticLM Followup")
        self.assertEqual(external_papers[0]["provenance"]["openalex_id"], "W9999999999")

    def test_external_flag_alone_does_not_change_local_claims_or_citation_links(self):
        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        package = self.research_cli(
            ResearchFullFlowTests.QUESTION_ONE,
            provider,
            verifier,
            ("--max-papers", "5", "--max-calls", "8", "--k", "1"),
        )["data"]
        self.assertFalse(package["search_protocol"]["external"]["enabled"])
        self.assertFalse(package["search_protocol"]["external"]["performed"])
        self.assertEqual(package["search_protocol"]["external"]["citation_neighbors"], [])
        self.assertEqual(
            {paper["origin"] for paper in package["papers"]}, {"local_search"}
        )
