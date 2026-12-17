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
import time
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
            self.work_id if work_id is None else work_id,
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


class ExtractValidationTests(ExtractTestBase):
    def ingest_two(self):
        ingested = self.ingest()
        passage_ids = [item["passage_id"] for item in ingested["passages"]]
        self.assertEqual(len(passage_ids), 2)
        return passage_ids[0], passage_ids[1]

    def test_invalid_provider_json_is_a_stable_error(self):
        self.ingest()
        provider = FakeJsonProvider(["this is not JSON"])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]], ["invalid_provider_json"]
        )
        self.assertEqual(len(provider.calls), 1)

    def test_unknown_claim_or_field_evidence_ids_are_rejected(self):
        p1, p2 = self.ingest_two()
        bad_claim = self.extract_claim_payload(p1)
        bad_claim["claims"][0]["evidence_ids"] = [p1, "no-such-passage"]
        bad_field = self.extract_claim_payload(p1)
        bad_field["claims"][0]["fields"][0]["evidence_ids"] = ["no-such-field-passage"]
        for label, response in (("claim", bad_claim), ("field", bad_field)):
            with self.subTest(where=label):
                provider = FakeJsonProvider([response])
                code, payload, _raw = self.run_extract(provider)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [item["code"] for item in payload["errors"]],
                    ["unknown_evidence_id"],
                )

    def test_claim_and_reported_field_require_evidence(self):
        p1, _p2 = self.ingest_two()
        no_claim_evidence = self.extract_claim_payload(p1)
        no_claim_evidence["claims"][0]["evidence_ids"] = []
        no_field_evidence = self.extract_claim_payload(p1)
        no_field_evidence["claims"][0]["fields"][0]["evidence_ids"] = []
        for label, response in (
            ("claim", no_claim_evidence),
            ("field", no_field_evidence),
        ):
            with self.subTest(where=label):
                provider = FakeJsonProvider([response])
                code, payload, _raw = self.run_extract(provider)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [item["code"] for item in payload["errors"]],
                    ["missing_evidence"],
                )

    def test_schema_rejects_extra_keys_wrong_types_and_missing_required_keys(self):
        p1, _p2 = self.ingest_two()
        base = self.extract_claim_payload(p1)

        cases = {}

        extra_top = json.loads(json.dumps(base))
        extra_top["extra"] = True
        cases["extra top-level key"] = extra_top

        extra_claim = json.loads(json.dumps(base))
        extra_claim["claims"][0]["extra"] = True
        cases["extra claim key"] = extra_claim

        missing_scope_key = json.loads(json.dumps(base))
        del missing_scope_key["claims"][0]["scope"]["budget"]
        cases["missing scope key"] = missing_scope_key

        extra_scope_key = json.loads(json.dumps(base))
        extra_scope_key["claims"][0]["scope"]["notes"] = "x"
        cases["extra scope key"] = extra_scope_key

        bad_scope_type = json.loads(json.dumps(base))
        bad_scope_type["claims"][0]["scope"]["model"] = 42
        cases["non-string scope value"] = bad_scope_type

        unknown_kind = json.loads(json.dumps(base))
        unknown_kind["claims"][0]["kind"] = "guess"
        cases["unknown kind"] = unknown_kind

        blank_proposition = json.loads(json.dumps(base))
        blank_proposition["claims"][0]["proposition"] = "   "
        cases["blank proposition"] = blank_proposition

        missing_claim_id = json.loads(json.dumps(base))
        del missing_claim_id["claims"][0]["claim_id"]
        cases["missing claim id"] = missing_claim_id

        duplicate_claim_ids = json.loads(json.dumps(base))
        duplicate_claim_ids["claims"].append(json.loads(json.dumps(base["claims"][0])))
        cases["duplicate claim ids"] = duplicate_claim_ids

        extra_field_key = json.loads(json.dumps(base))
        extra_field_key["claims"][0]["fields"][0]["extra"] = True
        cases["extra field key"] = extra_field_key

        bad_field_status = json.loads(json.dumps(base))
        bad_field_status["claims"][0]["fields"][0]["status"] = "verified"
        cases["unknown field status"] = bad_field_status

        list_field_value = json.loads(json.dumps(base))
        list_field_value["claims"][0]["fields"][0]["value"] = [75]
        cases["non-scalar field value"] = list_field_value

        blank_field_name = json.loads(json.dumps(base))
        blank_field_name["claims"][0]["fields"][0]["name"] = " "
        cases["blank field name"] = blank_field_name

        missing_field_evidence_key = json.loads(json.dumps(base))
        del missing_field_evidence_key["claims"][0]["fields"][0]["evidence_ids"]
        cases["missing field evidence key"] = missing_field_evidence_key

        duplicate_evidence_ids = json.loads(json.dumps(base))
        duplicate_evidence_ids["claims"][0]["evidence_ids"] = [p1, p1]
        cases["duplicate evidence ids"] = duplicate_evidence_ids

        for label, response in cases.items():
            with self.subTest(case=label):
                provider = FakeJsonProvider([response])
                code, payload, _raw = self.run_extract(provider)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [item["code"] for item in payload["errors"]],
                    ["invalid_extraction"],
                )

    def test_empty_fields_are_allowed_and_empty_claims_succeed(self):
        p1, _p2 = self.ingest_two()
        no_fields = self.extract_claim_payload(p1)
        no_fields["claims"][0]["fields"] = []
        provider = FakeJsonProvider([no_fields])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["claims"][0]["fields"], [])

        provider = FakeJsonProvider([{"claims": []}])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 0)
        self.assertEqual(payload["data"]["claims"], [])
        self.assertEqual(len(payload["data"]["evidence"]), 2)

    def test_field_status_rules_are_enforced(self):
        p1, _p2 = self.ingest_two()
        accepted = self.extract_claim_payload(p1)
        accepted["claims"][0]["fields"] = [
            {
                "name": "accuracy",
                "value": 75,
                "evidence_ids": [p1],
                "status": "reported",
            },
            {
                "name": "variance",
                "value": None,
                "evidence_ids": [],
                "status": "not_reported",
            },
            {
                "name": "error_bars",
                "value": None,
                "evidence_ids": [p1],
                "status": "ambiguous",
            },
        ]
        provider = FakeJsonProvider([accepted])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 0)
        self.assertEqual(len(payload["data"]["claims"][0]["fields"]), 3)

        invalid_fields = {
            "not_reported_with_value": {
                "name": "variance",
                "value": 0,
                "evidence_ids": [],
                "status": "not_reported",
            },
            "not_reported_with_evidence": {
                "name": "variance",
                "value": None,
                "evidence_ids": [p1],
                "status": "not_reported",
            },
            "reported_with_null": {
                "name": "accuracy",
                "value": None,
                "evidence_ids": [p1],
                "status": "reported",
            },
            "reported_without_evidence": {
                "name": "accuracy",
                "value": 75,
                "evidence_ids": [],
                "status": "reported",
            },
            "ambiguous_without_evidence": {
                "name": "error_bars",
                "value": None,
                "evidence_ids": [],
                "status": "ambiguous",
            },
        }
        for label, bad_field in invalid_fields.items():
            with self.subTest(case=label):
                response = self.extract_claim_payload(p1)
                response["claims"][0]["fields"] = [bad_field]
                provider = FakeJsonProvider([response])
                code, payload, _raw = self.run_extract(provider)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertIn(
                    payload["errors"][0]["code"],
                    {"invalid_extraction", "missing_evidence"},
                )

    def test_field_evidence_must_be_subset_of_claim_evidence(self):
        p1, p2 = self.ingest_two()
        response = self.extract_claim_payload(p1)
        response["claims"][0]["evidence_ids"] = [p1]
        response["claims"][0]["fields"][0]["evidence_ids"] = [p2]
        provider = FakeJsonProvider([response])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]],
            ["invalid_extraction"],
        )

    def test_numeric_unit_is_not_guessed_or_inferred(self):
        p1, _p2 = self.ingest_two()
        no_unit = self.extract_claim_payload(p1, unit=None)
        provider = FakeJsonProvider([no_unit])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 0)
        claim = payload["data"]["claims"][0]
        self.assertIsNone(claim["scope"]["unit"])
        self.assertEqual(claim["fields"][0]["value"], 75)

        guessed = self.extract_claim_payload(p1, unit="percentage points")
        provider = FakeJsonProvider([guessed])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]],
            ["ungrounded_unit"],
        )

    def test_provider_cannot_promote_assessment_above_unverified(self):
        p1, _p2 = self.ingest_two()
        promoted = self.extract_claim_payload(p1)
        promoted["claims"][0]["assessment"] = "supported"
        provider = FakeJsonProvider([promoted])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 0)
        self.assertEqual(
            payload["data"]["claims"][0]["assessment"], "unverified"
        )
        self.assertEqual(payload["data"]["claims"][0]["evidence_ids"], [p1])


class SlowFakeProvider(FakeJsonProvider):
    def generate_json(self, prompt, schema, limits):
        time.sleep(0.05)
        return super().generate_json(prompt, schema, limits)


class ExtractBudgetAndInputTests(ExtractTestBase):
    def prompt_data(self, prompt):
        body = prompt.split(DATA_START, 1)[1].split(DATA_END, 1)[0].strip()
        return json.loads(body)

    def test_work_without_matching_passages_is_no_passages_without_provider_call(self):
        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual([item["code"] for item in payload["errors"]], ["no_passages"])
        self.assertEqual(provider.calls, [])

        self.ingest()
        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(provider, question="zzzzunmatchedterm")
        self.assertEqual(code, 1)
        self.assertEqual([item["code"] for item in payload["errors"]], ["no_passages"])
        self.assertEqual(provider.calls, [])

    def test_unknown_work_and_blank_inputs_are_stable_errors(self):
        self.ingest()
        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(
            provider, work_id="00000000-0000-0000-0000-000000000000"
        )
        self.assertEqual(code, 1)
        self.assertEqual([item["code"] for item in payload["errors"]], ["work_not_found"])
        self.assertEqual(provider.calls, [])

        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(provider, question="   ")
        self.assertEqual(code, 1)
        self.assertEqual([item["code"] for item in payload["errors"]], ["invalid_question"])
        self.assertEqual(provider.calls, [])

        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(provider, work_id="   ")
        self.assertEqual(code, 1)
        self.assertEqual([item["code"] for item in payload["errors"]], ["invalid_work_id"])
        self.assertEqual(provider.calls, [])

    def test_invalid_budget_values_are_errors_without_provider_calls(self):
        self.ingest()
        cases = [
            (("--k", "0"), "invalid_k"),
            (("--k", "101"), "invalid_k"),
            (("--max-tokens", "0"), "invalid_max_tokens"),
            (("--max-tokens", "-5"), "invalid_max_tokens"),
            (("--timeout", "0"), "invalid_timeout"),
            (("--timeout", "-0.1"), "invalid_timeout"),
            (("--timeout", "nan"), "invalid_timeout"),
            (("--timeout", "inf"), "invalid_timeout"),
            (("--max-calls", "-1"), "invalid_max_calls"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                provider = FakeJsonProvider([])
                code, payload, _raw = self.run_extract(provider, *args)
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [item["code"] for item in payload["errors"]], [expected]
                )
                self.assertEqual(provider.calls, [])

    def test_non_numeric_budget_arguments_are_usage_errors(self):
        self.ingest()
        for option in ("--k", "--max-tokens", "--timeout", "--max-calls"):
            with self.subTest(option=option):
                provider = FakeJsonProvider([])
                code, payload, _raw = self.run_extract(provider, option, "not-a-number")
                self.assertEqual(code, 1)
                self.assertIsNone(payload["data"])
                self.assertEqual(
                    [item["code"] for item in payload["errors"]], ["usage_error"]
                )
                self.assertEqual(provider.calls, [])

    def test_zero_call_budget_exhausts_before_the_provider_is_called(self):
        self.ingest()
        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(provider, "--max-calls", "0")
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]], ["budget_exhausted"]
        )
        self.assertEqual(provider.calls, [])

    def test_token_budget_exhausts_before_a_prompt_that_does_not_fit(self):
        self.ingest()
        provider = FakeJsonProvider([])
        code, payload, _raw = self.run_extract(provider, "--max-tokens", "1")
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]], ["budget_exhausted"]
        )
        self.assertEqual(provider.calls, [])

    def test_token_budget_rejects_a_response_that_pushes_the_total_over_limit(self):
        ingested = self.ingest()
        p1 = ingested["passages"][0]["passage_id"]
        provider = FakeJsonProvider([self.extract_claim_payload(p1)])
        code, payload, _raw = self.run_extract(provider, "--max-tokens", "100000")
        self.assertEqual(code, 0)
        prompt_tokens = payload["data"]["usage"]["prompt_tokens"]
        self.assertEqual(
            provider.calls[0].limits.max_tokens, 100000 - prompt_tokens
        )

        provider = FakeJsonProvider(["x" * (prompt_tokens + 50)])
        code, payload, _raw = self.run_extract(
            provider, "--max-tokens", str(prompt_tokens + 1)
        )
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]], ["budget_exhausted"]
        )
        self.assertEqual(len(provider.calls), 1)

    def test_k_budget_limits_passages_in_the_prompt_and_evidence(self):
        html = (
            "<h1>A</h1>\n<p>synthetic alpha.</p>\n"
            "<h2>B</h2>\n<p>synthetic beta.</p>\n"
            "<h2>C</h2>\n<p>synthetic gamma.</p>\n"
        )
        ingested = self.ingest(html, name="many.html")
        passage_ids = {item["passage_id"] for item in ingested["passages"]}
        self.assertEqual(len(passage_ids), 3)
        provider = FakeJsonProvider([{"claims": []}])
        code, payload, _raw = self.run_extract(
            provider, "--k", "1", question="synthetic"
        )
        self.assertEqual(code, 0)
        data = payload["data"]
        self.assertEqual(data["k"], 1)
        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["evidence"]), 1)
        selected = data["evidence"][0]["passage_id"]
        prompt_data = self.prompt_data(provider.calls[0].prompt)
        self.assertEqual(len(prompt_data["passages"]), 1)
        self.assertEqual(prompt_data["passages"][0]["passage_id"], selected)
        for other in passage_ids - {selected}:
            self.assertNotIn(other, provider.calls[0].prompt)

    def test_timeout_and_call_limits_reach_the_provider(self):
        self.ingest()
        provider = FakeJsonProvider([{"claims": []}])
        code, payload, _raw = self.run_extract(
            provider,
            "--timeout",
            "2.5",
            "--max-calls",
            "2",
            "--max-tokens",
            "50000",
            "--k",
            "2",
        )
        self.assertEqual(code, 0)
        data = payload["data"]
        self.assertEqual(
            data["budgets"],
            {
                "k": 2,
                "max_tokens": 50000,
                "timeout_seconds": 2.5,
                "max_calls": 2,
            },
        )
        self.assertEqual(data["usage"]["calls"], 1)
        call = provider.calls[0]
        self.assertEqual(call.limits.timeout_seconds, 2.5)
        self.assertEqual(call.limits.max_calls, 2)
        self.assertEqual(
            call.limits.max_tokens, 50000 - data["usage"]["prompt_tokens"]
        )

    def test_provider_exception_and_timeout_become_stable_errors(self):
        p1 = self.ingest()["passages"][0]["passage_id"]
        provider = FakeJsonProvider([RuntimeError("synthetic provider failure")])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 1)
        self.assertEqual([item["code"] for item in payload["errors"]], ["provider_error"])

        provider = FakeJsonProvider([TimeoutError("synthetic timeout")])
        code, payload, _raw = self.run_extract(provider)
        self.assertEqual(code, 1)
        self.assertEqual(
            [item["code"] for item in payload["errors"]], ["provider_timeout"]
        )

        provider = SlowFakeProvider([self.extract_claim_payload(p1)])
        code, payload, _raw = self.run_extract(provider, "--timeout", "0.01")
        self.assertEqual(code, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(
            [item["code"] for item in payload["errors"]], ["provider_timeout"]
        )
        self.assertEqual(len(provider.calls), 1)


if __name__ == "__main__":
    unittest.main()
