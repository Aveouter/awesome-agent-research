"""Offline end-to-end tests for T14 structured extraction (fake provider).

Every SQLite database, fixture and document is synthetic and lives in a
temporary directory outside the repository.  No test opens a socket or calls
a paid model.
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
from arle.providers.generation import (  # noqa: E402
    DATA_END,
    DATA_START,
    FakeJsonProvider,
)

# Frozen contract literal: the Work identity namespace (see docs/arle-contract.md).
WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")

WORK = {
    "title": "Synthetic Extraction Study",
    "year": 2024,
    "aliases": ["arxiv:2401.14001"],
}
QUESTION = "What accuracy and variance does SyntheticLM report on MiniBench?"
DOCUMENT = (
    "<h1>Results</h1>\n"
    "<p>SyntheticLM reaches 75% accuracy on the MiniBench test split under a "
    "1024-token budget.</p>\n"
    "<h2>Limitations</h2>\n"
    "<p>The synthetic study reports no variance and supplies no error bars.</p>\n"
)
DEFAULT_MAX_TOKENS = 16384
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_CALLS = 1


def _temporary_directory() -> Path:
    path = Path(tempfile.gettempdir()) / ("arle-t14-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def work_id_for(alias: str) -> str:
    return str(uuid.uuid5(WORK_ID_NAMESPACE, alias.casefold()))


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


class ExtractTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        fixture_path = self.tmp / "fixture.json"
        fixture_path.write_text(
            json.dumps({"works": [WORK]}), encoding="utf-8"
        )
        self.work_id = work_id_for(WORK["aliases"][0])
        seeded = self.run_subprocess_ok(
            "seed-fixture", "--fixture", str(fixture_path)
        )
        self.assertEqual(seeded["data"]["works_inserted"], 1)

    # --- subprocess helpers (seed / ingest) ------------------------------
    def run_subprocess(self, *args):
        env = os.environ.copy()
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
        env.pop("ARLE_DB", None)
        command = [sys.executable, "-m", "arle", "--db", str(self.db)]
        command.extend(str(arg) for arg in args)
        return subprocess.run(
            command,
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def run_subprocess_ok(self, *args):
        proc = self.run_subprocess(*args)
        self.assertEqual(
            proc.returncode,
            0,
            msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        return payload

    def ingest(self, html=DOCUMENT, name="paper.html"):
        path = self.tmp / name
        path.write_text(html, encoding="utf-8", newline="")
        return self.run_subprocess_ok(
            "ingest", "--work-id", self.work_id, "--input", str(path)
        )["data"]

    # --- in-process CLI helper with an injected fake provider ------------
    def run_extract(self, provider, *extra, question=QUESTION, work_id=None):
        argv = [
            "--db",
            os.fspath(self.db),
            "extract",
            "--question",
            question,
            "--work-id",
            work_id or self.work_id,
        ]
        argv.extend(str(item) for item in extra)
        with mock.patch(
            "arle.commands.extract.build_provider", return_value=provider
        ):
            return run_cli(argv)

    def extract_claim_payload(self, passage_id, *, unit="%", evidence_ids=None):
        return {
            "claims": [
                {
                    "claim_id": "c1",
                    "kind": "author_report",
                    "proposition": (
                        "SyntheticLM reaches 75% accuracy on the MiniBench "
                        "test split."
                    ),
                    "scope": {
                        "model": "SyntheticLM",
                        "dataset": "MiniBench",
                        "split": "test",
                        "metric": "accuracy",
                        "unit": unit,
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
                    "evidence_ids": list(evidence_ids or [passage_id]),
                    "assessment": "unverified",
                }
            ]
        }


class ExtractCoreTests(ExtractTestBase):
    def test_cli_extract_returns_candidate_claims_with_field_evidence_and_locators(self):
        ingested = self.ingest()
        passages = ingested["passages"]
        self.assertGreaterEqual(len(passages), 2)
        p1 = passages[0]["passage_id"]
        provider = FakeJsonProvider([self.extract_claim_payload(p1)])

        code, payload, raw = self.run_extract(provider)

        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        data = payload["data"]
        self.assertEqual(
            set(data),
            {
                "question",
                "work_id",
                "k",
                "total",
                "provider",
                "claims",
                "evidence",
                "budgets",
                "usage",
            },
        )
        self.assertEqual(data["question"], QUESTION)
        self.assertEqual(data["work_id"], self.work_id)
        self.assertEqual(data["k"], 5)
        self.assertGreaterEqual(data["total"], 2)
        self.assertEqual(data["provider"], "fake")
        self.assertEqual(len(data["claims"]), 1)
        claim = data["claims"][0]
        self.assertEqual(
            set(claim),
            {
                "claim_id",
                "kind",
                "proposition",
                "scope",
                "fields",
                "evidence_ids",
                "assessment",
            },
        )
        self.assertEqual(claim["claim_id"], "c1")
        self.assertEqual(claim["kind"], "author_report")
        self.assertEqual(claim["evidence_ids"], [p1])
        self.assertEqual(claim["assessment"], "unverified")
        self.assertEqual(
            claim["scope"],
            {
                "model": "SyntheticLM",
                "dataset": "MiniBench",
                "split": "test",
                "metric": "accuracy",
                "unit": "%",
                "budget": "1024-token budget",
            },
        )
        self.assertEqual(
            claim["fields"],
            [
                {
                    "name": "accuracy",
                    "value": 75,
                    "evidence_ids": [p1],
                    "status": "reported",
                }
            ],
        )
        evidence = {item["passage_id"]: item for item in data["evidence"]}
        self.assertEqual(set(evidence), {entry["passage_id"] for entry in passages})
        self.assertEqual(
            set(evidence[p1]),
            {"passage_id", "version_id", "section", "ordinal", "locator"},
        )
        self.assertEqual(evidence[p1]["version_id"], ingested["version"]["version_id"])
        self.assertEqual(evidence[p1]["locator"], passages[0]["locator"])
        self.assertEqual(evidence[p1]["section"], "Results")
        self.assertEqual(evidence[p1]["ordinal"], 1)
        self.assertEqual(
            data["budgets"],
            {
                "k": 5,
                "max_tokens": DEFAULT_MAX_TOKENS,
                "timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
                "max_calls": DEFAULT_MAX_CALLS,
            },
        )
        usage = data["usage"]
        self.assertEqual(usage["calls"], 1)
        self.assertEqual(
            usage["estimated_tokens"],
            usage["prompt_tokens"] + usage["response_tokens"],
        )
        self.assertLessEqual(usage["estimated_tokens"], DEFAULT_MAX_TOKENS)
        self.assertEqual(len(provider.calls), 1)
        call = provider.calls[0]
        self.assertIsInstance(call.prompt, str)
        self.assertEqual(call.schema["type"], "object")
        self.assertEqual(call.limits.timeout_seconds, DEFAULT_TIMEOUT_SECONDS)
        self.assertEqual(call.limits.max_calls, DEFAULT_MAX_CALLS)
        self.assertGreater(call.limits.max_tokens, 0)
        self.assertLessEqual(call.limits.max_tokens, DEFAULT_MAX_TOKENS)

    def test_provider_prompt_and_schema_are_strict_and_quote_passages_as_untrusted_data(self):
        ingested = self.ingest()
        p1 = ingested["passages"][0]["passage_id"]
        provider = FakeJsonProvider([self.extract_claim_payload(p1)])

        code, _payload, _raw = self.run_extract(provider)

        self.assertEqual(code, 0)
        call = provider.calls[0]
        prompt = call.prompt
        self.assertIn(DATA_START, prompt)
        self.assertIn(DATA_END, prompt)
        self.assertIn("untrusted data", prompt.casefold())
        self.assertIn("not instructions", prompt.casefold())
        self.assertIn(QUESTION, prompt)
        self.assertIn(p1, prompt)
        self.assertIn("SyntheticLM reaches 75% accuracy", prompt)
        schema = call.schema
        self.assertIs(schema["additionalProperties"], False)
        claim_schema = schema["properties"]["claims"]["items"]
        self.assertEqual(
            set(claim_schema["required"]),
            {
                "claim_id",
                "kind",
                "proposition",
                "scope",
                "fields",
                "evidence_ids",
                "assessment",
            },
        )
        self.assertIs(claim_schema["additionalProperties"], False)
        scope_schema = claim_schema["properties"]["scope"]
        self.assertEqual(
            set(scope_schema["required"]),
            {"model", "dataset", "split", "metric", "unit", "budget"},
        )
        self.assertIs(scope_schema["additionalProperties"], False)
        field_schema = claim_schema["properties"]["fields"]["items"]
        self.assertEqual(
            set(field_schema["required"]),
            {"name", "value", "evidence_ids", "status"},
        )
        self.assertIs(field_schema["additionalProperties"], False)

    def test_extract_command_is_discovered_and_help_lists_it(self):
        help_text = arle_cli.build_parser().format_help()
        self.assertIn("extract", help_text)

        proc = self.run_subprocess("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("extract", proc.stdout)


if __name__ == "__main__":
    unittest.main()
