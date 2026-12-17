"""Independent acceptance tests for T21: an Auto Research client over MCP stdio.

The client lives in `examples/auto_research_client.py` and only imports the
standard library plus the official MCP SDK.  These tests use a temporary
directory for every database, fixture and output.  The SDK-dependent tests
are skipped when the optional `[mcp]` extra is not installed.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
CLIENT = ROOT / "examples" / "auto_research_client.py"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:  # the SDK-dependent tests run only when the optional [mcp] extra exists
    import mcp as _mcp_sdk  # noqa: F401

    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False

_CLIENT_MODULE = None


def _client():
    global _CLIENT_MODULE
    if _CLIENT_MODULE is None:
        spec = importlib.util.spec_from_file_location(
            "arle_auto_research_client_under_test", CLIENT
        )
        if spec is None or spec.loader is None:
            raise AssertionError("examples/auto_research_client.py does not exist")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _CLIENT_MODULE = module
    return _CLIENT_MODULE


def _canonical_sha256(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _valid_package() -> dict:
    """A tiny, internally consistent evidence package shaped like T18 data."""
    package = {
        "schema_version": "1.0",
        "run_id": "run-1",
        "question": "What accuracy does SyntheticLM report?",
        "corpus_snapshot": {"snapshot_id": "s", "algorithm": "sha256"},
        "papers": [
            {
                "work_id": "w1",
                "claim_ids": ["c1"],
                "evidence_ids": ["e1"],
                "title": "SyntheticLM Accuracy Study",
                "origin": "local_search",
            }
        ],
        "claims": [
            {
                "claim_id": "c1",
                "work_id": "w1",
                "evidence_ids": ["e1"],
                "relations": [
                    {"evidence_id": "e1", "relation": "supported", "reason": "quoted"}
                ],
                "checks": [],
                "fields": [
                    {
                        "name": "baseline",
                        "value": "no fine-tuning",
                        "evidence_ids": ["e1"],
                        "status": "reported",
                    }
                ],
                "assessment": "supported",
                "proposition": "SyntheticLM reaches 75% accuracy.",
                "kind": "author_report",
                "scope": {
                    "model": "SyntheticLM",
                    "dataset": "MiniBench",
                    "split": "test",
                    "metric": "accuracy",
                    "unit": "%",
                    "budget": "1024-token budget",
                },
                "reason": "The quoted passage supports the claim.",
                "round": 1,
            }
        ],
        "evidence": [
            {
                "evidence_id": "e1",
                "work_id": "w1",
                "claim_ids": ["c1"],
                "text": "SyntheticLM reaches 75% accuracy on MiniBench.",
                "content_sha256": "0" * 64,
            }
        ],
        "comparisons": None,
        "citations": [
            {
                "citekey": "syntheticlm2025",
                "work_id": "w1",
                "claim_ids": ["c1"],
                "evidence_ids": ["e1"],
                "source_links": [],
                "csl": {"id": "syntheticlm2025"},
            }
        ],
        "open_questions": [
            {
                "open_question_id": "oq-1",
                "code": "claim_insufficient_evidence",
                "question": "What independent evidence would support claim c1?",
                "detail": "Only one synthetic source is quoted.",
                "work_ids": ["w1"],
                "claim_ids": ["c1"],
                "evidence_ids": ["e1"],
            }
        ],
        "search_protocol": {},
        "execution": {
            "stop_reason": "completed",
            "stop_detail": "At least one substantive assessment exists.",
            "budget_events": [],
            "provider_errors": [],
            "pending_claims": [],
        },
    }
    return package


def _valid_get_run(package: dict) -> dict:
    return {
        "run": {
            "run_id": package["run_id"],
            "question": package["question"],
            "stop_reason": package["execution"]["stop_reason"],
        },
        "package": package,
        "artifacts": [
            {
                "artifact_id": "a1",
                "ordinal": 0,
                "kind": "evidence_package",
                "content": package,
                "content_sha256": _canonical_sha256(package),
                "created_at": "2025-01-01T00:00:00Z",
            }
        ],
    }


class ClientSourceContractTests(unittest.TestCase):
    def test_client_uses_only_stdlib_and_mcp_sdk_imports(self):
        self.assertTrue(CLIENT.exists(), "the T21 example client must exist")
        source = CLIENT.read_text(encoding="utf-8")
        self.assertTrue(source.startswith("#!/usr/bin/env python3"))
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "the client must not use relative imports")
                imported.add((node.module or "").split(".")[0])
        self.assertNotIn("arle", imported)
        allowed = set(sys.stdlib_module_names) | {"mcp", "__future__"}
        self.assertEqual(imported - allowed, set(), imported - allowed)


class VerifyPackageTests(unittest.TestCase):
    def test_accepts_a_backlinked_package_and_get_run_round_trip(self):
        package = _valid_package()
        result = _client().verify_package(
            package, _valid_get_run(package), question=package["question"]
        )
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["checked"]["get_run_round_trip"])

    def test_reports_a_claim_that_cites_missing_evidence(self):
        package = _valid_package()
        package["evidence"] = []
        result = _client().verify_package(package, _valid_get_run(package))
        self.assertFalse(result["ok"])
        codes = [error["code"] for error in result["errors"]]
        self.assertIn("claim_evidence_missing", codes)

    def test_reports_a_missing_get_run_evidence_package(self):
        package = _valid_package()
        get_run = _valid_get_run(package)
        get_run["package"] = None
        result = _client().verify_package(package, get_run)
        self.assertFalse(result["ok"])
        codes = [error["code"] for error in result["errors"]]
        self.assertTrue(
            "get_run_package_mismatch" in codes or "get_run_package_missing" in codes,
            codes,
        )

    def test_reports_duplicate_claim_ids(self):
        package = _valid_package()
        package["claims"].append(copy.deepcopy(package["claims"][0]))
        result = _client().verify_package(package, _valid_get_run(package))
        self.assertFalse(result["ok"])
        self.assertIn("duplicate_id", [error["code"] for error in result["errors"]])

    def test_reported_baseline_field_becomes_a_linked_candidate(self):
        package = _valid_package()
        candidates = _client().baseline_candidates(package)
        matching = [item for item in candidates if item["name"] == "no fine-tuning"]
        self.assertEqual(len(matching), 1, candidates)
        candidate = matching[0]
        self.assertEqual(candidate["claim_ids"], ["c1"])
        self.assertEqual(candidate["evidence_ids"], ["e1"])
        self.assertEqual(candidate["source"], "reported_baseline_field")
        self.assertEqual(candidate["status"], "candidate_only")

    def test_baseline_text_mentions_are_labelled_candidate_leads(self):
        package = _valid_package()
        claim = package["claims"][0]
        claim["fields"] = []
        claim["proposition"] = "The single-agent baseline reaches 62% accuracy on MiniBench."
        package["evidence"][0]["text"] = claim["proposition"]
        candidates = _client().baseline_candidates(package)
        self.assertTrue(candidates, candidates)
        self.assertEqual({item["source"] for item in candidates}, {"baseline_mention"})
        candidate = candidates[0]
        self.assertEqual(candidate["name"], "single-agent baseline")
        self.assertEqual(candidate["claim_ids"], ["c1"])
        self.assertEqual(candidate["evidence_ids"], ["e1"])
        self.assertIn("single-agent baseline", candidate["quote"])
        self.assertEqual(candidate["status"], "candidate_only")


SCRIPTED_SERVER = ROOT / "tests" / "arle_t21_scripted_server.py"

# Synthetic MA/RA corpora used only by these tests.  Nothing here is a real
# paper, a real metric or a real experiment; all URLs are .invalid.
SCENARIOS = {
    "ma": {
        "question": "What accuracy does Synthetic DebateLM report on the MiniBench test split?",
        "metric": "accuracy",
        "unit": "%",
        "task": "QA",
        "baseline": "single-agent",
        "version": "v1",
        "scope": {
            "model": "Synthetic DebateLM",
            "dataset": "MiniBench",
            "split": "test",
            "metric": "accuracy",
            "unit": "%",
            "budget": "1024-token budget",
        },
        "works": [
            {
                "title": "Synthetic DebateLM Multi-Agent Accuracy Study",
                "alias": "arxiv:2501.21001",
                "value": 81,
                "text": "Synthetic DebateLM reaches 81% accuracy on the MiniBench test split using multi-agent debate, under the 1024-token budget with the single-agent baseline for the QA task, version v1.",
            },
            {
                "title": "Synthetic DebateLM Multi-Agent Accuracy Replication",
                "alias": "arxiv:2501.21002",
                "value": 62,
                "text": "Synthetic DebateLM reaches 62% accuracy on the MiniBench test split using multi-agent debate, under the 1024-token budget with the single-agent baseline for the QA task, version v1.",
            },
        ],
    },
    "ra": {
        "question": "What recall does Synthetic Research Agent report on the SyntheticLit test split?",
        "metric": "recall",
        "unit": "%",
        "task": "literature synthesis",
        "baseline": "retrieval-only",
        "version": "v1",
        "scope": {
            "model": "Synthetic Research Agent",
            "dataset": "SyntheticLit",
            "split": "test",
            "metric": "recall",
            "unit": "%",
            "budget": "4096-token budget",
        },
        "works": [
            {
                "title": "Synthetic Research Agent Recall Study",
                "alias": "arxiv:2501.21003",
                "value": 78,
                "text": "Synthetic Research Agent reaches 78% recall on the SyntheticLit test split under the 4096-token budget with the retrieval-only baseline for the literature synthesis task, version v1.",
            },
            {
                "title": "Synthetic Research Agent Recall Replication",
                "alias": "arxiv:2501.21004",
                "value": 51,
                "text": "Synthetic Research Agent reaches 51% recall on the SyntheticLit test split under the 4096-token budget with the retrieval-only baseline for the literature synthesis task, version v1.",
            },
        ],
    },
}


def _temporary_directory() -> Path:
    path = Path(tempfile.gettempdir()) / ("arle-t21-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _run_arle_cli(*argv):
    import io
    from arle import cli as arle_cli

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
    return code, json.loads(raw.decode("utf-8"))


def _seed_scenario(tmp: Path, scenario: str) -> dict:
    from arle.catalog import work_id_for_alias

    definition = SCENARIOS[scenario]
    db = tmp / (scenario + ".sqlite")
    fixture = {
        "schema_version": "1.0",
        "works": [
            {"title": work["title"], "year": 2025, "aliases": [work["alias"]]}
            for work in definition["works"]
        ],
    }
    fixture_path = tmp / (scenario + "-fixture.json")
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
    code, payload = _run_arle_cli("--db", str(db), "seed-fixture", "--fixture", str(fixture_path))
    assert code == 0 and payload["errors"] == [], payload
    assert payload["data"]["works_inserted"] == len(definition["works"]), payload

    specs = {}
    work_ids = []
    passage_ids = []
    for position, work in enumerate(definition["works"]):
        work_id = work_id_for_alias(work["alias"])
        html_path = tmp / ("%s-%d.html" % (scenario, position))
        html_path.write_text(
            "<h1>Results</h1>\n<p>%s</p>" % work["text"], encoding="utf-8"
        )
        code, payload = _run_arle_cli(
            "--db", str(db), "ingest",
            "--work-id", work_id, "--input", str(html_path),
            "--source-url", "https://example.invalid/%s-%d.html" % (scenario, position),
            "--version-label", "v1",
        )
        assert code == 0 and payload["errors"] == [], payload
        passage_id = payload["data"]["passages"][0]["passage_id"]
        work_ids.append(work_id)
        passage_ids.append(passage_id)
        specs[work_id] = {
            "proposition": work["text"],
            "scope": dict(definition["scope"]),
            "metric": definition["metric"],
            "value": work["value"],
            "baseline": definition["baseline"],
            "task": definition["task"],
            "version": definition["version"],
        }
    specs_path = tmp / (scenario + "-specs.json")
    specs_path.write_text(json.dumps(specs, ensure_ascii=False), encoding="utf-8")
    return {
        "db": db,
        "question": definition["question"],
        "work_ids": work_ids,
        "passage_ids": passage_ids,
        "specs_path": specs_path,
    }


def _client_env(include_src: bool = True) -> dict:
    env = os.environ.copy()
    env.pop("ARLE_DB", None)
    env["PYTHONUTF8"] = "1"
    existing = env.get("PYTHONPATH", "")
    parts = ([str(SRC)] if include_src else []) + ([existing] if existing else [])
    if parts:
        env["PYTHONPATH"] = os.pathsep.join(parts)
    else:
        env.pop("PYTHONPATH", None)
    return env


def _run_client(argv, *, env=None, cwd=None, script=CLIENT, timeout=180):
    return subprocess.run(
        [sys.executable, str(script), *argv],
        cwd=str(cwd or ROOT),
        env=env if env is not None else _client_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _assert_backlinks(case: unittest.TestCase, report: dict) -> None:
    claims = {item["claim_id"]: item for item in report["claims"]}
    evidence = {item["evidence_id"]: item for item in report["evidence"]}
    for claim in report["claims"]:
        for evidence_id in claim["evidence_ids"]:
            case.assertIn(evidence_id, evidence)
            case.assertIn(claim["claim_id"], evidence[evidence_id]["claim_ids"])
        for relation in claim["relations"]:
            case.assertIn(relation["evidence_id"], evidence)
    for item in report["evidence"]:
        for claim_id in item["claim_ids"]:
            case.assertIn(claim_id, claims)
            case.assertIn(item["evidence_id"], claims[claim_id]["evidence_ids"])
    for citation in report["citations"]:
        for claim_id in citation["claim_ids"]:
            case.assertIn(claim_id, claims)
            case.assertEqual(claims[claim_id]["work_id"], citation["work_id"])
        for evidence_id in citation["evidence_ids"]:
            case.assertIn(evidence_id, evidence)
    for candidate in report["baseline_candidates"]:
        case.assertTrue(candidate["claim_ids"], candidate)
        case.assertTrue(candidate["evidence_ids"], candidate)
        for claim_id in candidate["claim_ids"]:
            case.assertIn(claim_id, claims)
        for evidence_id in candidate["evidence_ids"]:
            case.assertIn(evidence_id, evidence)
    for candidate in report["related_work_candidates"]:
        for claim_id in candidate["claim_ids"]:
            case.assertIn(claim_id, claims)
        for evidence_id in candidate["evidence_ids"]:
            case.assertIn(evidence_id, evidence)
    pending_claim_ids = {
        item.get("claim_id")
        for item in report["status"].get("pending_claims", [])
        if isinstance(item, dict)
    }
    for question in report["open_questions"]:
        for claim_id in question["claim_ids"]:
            case.assertTrue(
                claim_id in claims or claim_id in pending_claim_ids,
                "open question claim %r is neither a claim nor a pending claim" % claim_id,
            )
        for evidence_id in question["evidence_ids"]:
            case.assertIn(evidence_id, evidence)


@unittest.skipUnless(HAVE_MCP, "install the optional [mcp] extra to run")
class AutoResearchClientStdioTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.data = _seed_scenario(self.tmp, "ma")
        self.report_path = self.tmp / "report.json"
        self.package_path = self.tmp / "package.json"

    def _invoke(self, *extra, question=None, include_src=True):
        argv = [
            "--db", str(self.data["db"]),
            "--question", question or self.data["question"],
            "--out", str(self.report_path),
            "--package-out", str(self.package_path),
            *extra,
        ]
        return _run_client(argv, env=_client_env(include_src))

    def _load_outputs(self):
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        package = json.loads(self.package_path.read_text(encoding="utf-8"))
        return report, package

    def test_search_research_get_run_returns_a_parseable_backlinked_brief(self):
        proc = self._invoke(
            "--max-papers", "2", "--max-calls", "8", "--max-seconds", "90",
            "--k", "2", "--call-timeout", "10",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        report, package = self._load_outputs()
        self.assertEqual(report["schema_version"], "1.0")
        self.assertEqual(report["report_kind"], "arle-auto-research-client-report-v1")
        self.assertEqual(report["transport"], "mcp-stdio")
        self.assertEqual(report["question"], self.data["question"])
        self.assertEqual(report["run_id"], package["run_id"])
        self.assertTrue(report["verification"]["ok"], report["verification"]["errors"])
        self.assertTrue(report["verification"]["checked"]["get_run_round_trip"])
        self.assertEqual(report["claims"], package["claims"])
        self.assertEqual(report["evidence"], package["evidence"])
        self.assertEqual(report["citations"], package["citations"])
        self.assertEqual(report["open_questions"], package["open_questions"])
        # The default deterministic fake verifier abstains, but still returns
        # source-backed claims, citations and explicit open questions.
        self.assertGreater(len(package["claims"]), 0)
        self.assertEqual(package["execution"]["stop_reason"], "insufficient_evidence")
        self.assertFalse(report["status"]["evidence_sufficient"])
        self.assertIn("insufficient evidence", report["status"]["message"].lower())
        codes = {item["code"] for item in package["open_questions"]}
        self.assertIn("claim_insufficient_evidence", codes)
        self.assertTrue(report["search"]["queries"])
        self.assertTrue(report["search"]["works"])
        found_ids = {work["work_id"] for work in report["search"]["works"]}
        self.assertTrue(set(self.data["work_ids"]) & found_ids)
        self.assertTrue(report["related_work_candidates"])
        self.assertTrue(report["baseline_candidates"])
        self.assertEqual(report["claims"][0]["assessment"], "insufficient")
        _assert_backlinks(self, report)
        json.dumps(report, ensure_ascii=False)
        json.dumps(package, ensure_ascii=False)

    def test_unknown_question_reports_missing_sources_and_insufficient_evidence(self):
        proc = self._invoke(
            "--max-papers", "2", "--max-calls", "2",
            question="What is the airspeed velocity of an unladen swallow?",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        report, package = self._load_outputs()
        self.assertTrue(report["verification"]["ok"], report["verification"]["errors"])
        self.assertEqual(package["execution"]["stop_reason"], "insufficient_evidence")
        self.assertEqual(report["claims"], [])
        self.assertFalse(report["status"]["evidence_sufficient"])
        self.assertIn("insufficient evidence", report["status"]["message"].lower())
        self.assertEqual(report["status"]["missing_sources"][0]["code"], "no_local_candidates")
        self.assertTrue(any(item["code"] == "no_local_candidates" for item in report["open_questions"]))

    def test_budget_stop_is_explicit_and_keeps_the_partial_package(self):
        proc = self._invoke(
            "--max-papers", "2", "--max-calls", "1", "--max-seconds", "90", "--k", "2"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        report, package = self._load_outputs()
        self.assertTrue(report["verification"]["ok"], report["verification"]["errors"])
        self.assertEqual(package["execution"]["stop_reason"], "budget_exhausted")
        self.assertTrue(report["status"]["budget_stopped"])
        self.assertTrue(report["status"]["budget_events"])
        self.assertEqual(report["status"]["budget_events"][0]["code"], "max_calls")
        self.assertIn("budget_exhausted", report["status"]["message"])
        self.assertTrue(any(item["code"] == "budget_exhausted" for item in report["open_questions"]))
        self.assertGreater(report["status"]["pending_claim_count"], 0)
        _assert_backlinks(self, report)

    def test_stdout_json_is_parseable_and_summary_is_stderr_only(self):
        argv = [
            "--db", str(self.data["db"]),
            "--question", self.data["question"],
            "--max-papers", "2", "--max-calls", "8", "--max-seconds", "90", "--k", "2",
            "--summary",
        ]
        proc = _run_client(argv, env=_client_env())
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        report = json.loads(proc.stdout)
        self.assertEqual(report["report_kind"], "arle-auto-research-client-report-v1")
        self.assertTrue(report["verification"]["ok"], report["verification"]["errors"])
        self.assertIn("stop_reason:", proc.stderr)
        self.assertIn("insufficient evidence", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_mcp_tool_error_envelope_is_surfaced_as_a_structured_failure(self):
        proc = self._invoke("--max-papers", "101")
        self.assertEqual(proc.returncode, 2, proc.stderr[-2000:])
        error = json.loads(proc.stderr)
        self.assertEqual(error["report_kind"], "arle-auto-research-client-error-v1")
        self.assertEqual(error["errors"][0]["code"], "invalid_max_papers")
        self.assertEqual(error["errors"][0]["tool"], "research")
        self.assertFalse(self.report_path.exists())


@unittest.skipUnless(HAVE_MCP, "install the optional [mcp] extra to run")
class ScriptedMaLARE2ETests(unittest.TestCase):
    """Richer synthetic MA and RA questions with a scripted test-only provider."""

    maxDiff = None

    def test_ma_and_ra_questions_report_supported_claims_and_reported_baselines(self):
        for scenario in ("ma", "ra"):
            with self.subTest(scenario=scenario):
                tmp = _temporary_directory()
                self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
                data = _seed_scenario(tmp, scenario)
                report_path = tmp / "report.json"
                package_path = tmp / "package.json"
                client_copy = tmp / "auto_research_client.py"
                shutil.copy2(CLIENT, client_copy)
                self.assertFalse((tmp / ".git").exists())
                argv = [
                    "--question", data["question"],
                    "--server-command", sys.executable,
                    "--server-arg=" + str(SCRIPTED_SERVER),
                    "--server-arg=--db", "--server-arg=" + str(data["db"]),
                    "--server-arg=--specs", "--server-arg=" + str(data["specs_path"]),
                    "--max-papers", "2", "--max-calls", "8", "--max-seconds", "90",
                    "--k", "2", "--out", str(report_path),
                    "--package-out", str(package_path),
                ]
                proc = _run_client(
                    argv,
                    env=_client_env(include_src=False),
                    cwd=tmp,
                    script=client_copy,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
                report = json.loads(report_path.read_text(encoding="utf-8"))
                package = json.loads(package_path.read_text(encoding="utf-8"))
                self.assertTrue(report["verification"]["ok"], report["verification"]["errors"])
                self.assertEqual(package["execution"]["stop_reason"], "completed")
                self.assertTrue(report["status"]["evidence_sufficient"])
                self.assertEqual([claim["assessment"] for claim in package["claims"]], ["supported", "supported"])
                self.assertGreaterEqual(len(package["citations"]), 1)
                self.assertGreaterEqual(len(report["baseline_candidates"]), 1)
                baseline_names = {item["name"] for item in report["baseline_candidates"]}
                expected = SCENARIOS[scenario]["baseline"]
                self.assertIn(expected, baseline_names)
                self.assertTrue(
                    all(item["source"] == "reported_baseline_field" for item in report["baseline_candidates"]),
                    report["baseline_candidates"],
                )
                self.assertGreaterEqual(report["comparison_summary"]["conflict_count"], 1)
                self.assertEqual(report["comparison_summary"]["synthesis_status"], "conditional_conflict")
                self.assertTrue(report["open_questions"])
                _assert_backlinks(self, report)


if __name__ == "__main__":
    unittest.main()
