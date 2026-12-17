"""Offline end-to-end tests for T16 cross-paper comparison and conditional synthesis.

Every SQLite database, HTML document, request and report is synthetic and lives
in a temporary directory outside the repository.  Scripted verification
providers stand in for T15 semantics; no test opens a socket or reads a real
paper, note, attachment or database.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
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
from arle.providers.generation import FakeJsonProvider  # noqa: E402

DEFAULT_SCOPE = {
    "model": "SyntheticLM",
    "dataset": "MiniBench",
    "split": "test",
    "metric": "accuracy",
    "unit": "%",
    "budget": "1024-token budget",
}
DEFAULT_METADATA = {"version": "v1", "baseline": "no fine-tuning", "task": "QA"}
QUESTION = "Does SyntheticLM improve accuracy on the MiniBench test split?"


def _temporary_directory() -> Path:
    # tempfile.mkdtemp(mode=0o700) creates an ACL a confined Windows token
    # cannot write into; Path.mkdir inherits the writable temp ACL instead.
    path = Path(tempfile.gettempdir()) / ("arle-t16-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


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


class CompareTestBase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self._work_seq = 0

    # --- process helpers --------------------------------------------------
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

    def run_cli_ok(self, *args):
        code, payload, raw = run_cli(["--db", str(self.db), *args])
        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [], msg=raw.decode("utf-8"))
        return payload

    # --- fixture construction --------------------------------------------
    def seed_work(self, title=None, alias=None):
        self._work_seq += 1
        if alias is None:
            alias = "arxiv:2401.16%03d" % self._work_seq
        work = {
            "title": title or ("Synthetic Comparison Study %d" % self._work_seq),
            "year": 2024,
            "aliases": [alias],
        }
        path = self.tmp / ("work-%d.json" % self._work_seq)
        path.write_text(json.dumps({"works": [work]}), encoding="utf-8")
        seeded = self.run_subprocess_ok("seed-fixture", "--fixture", str(path))
        self.assertEqual(seeded["data"]["works_inserted"], 1)
        # Work ids are derived from the canonical first alias.
        from arle.catalog import work_id_for_alias

        return work_id_for_alias(alias)

    def result_text(
        self,
        value,
        unit="%",
        *,
        scope=None,
        metadata=None,
        tail="",
    ):
        scope = {**DEFAULT_SCOPE, **(scope or {})}
        metadata = {**DEFAULT_METADATA, **(metadata or {})}
        if unit is None and "unit" not in (scope or {}):
            unit = None
        if unit == "%":
            quantity = "%s%%" % value
        elif unit == "proportion":
            quantity = "a proportion of %s" % value
        elif unit is None:
            quantity = "%s" % value
        else:
            quantity = "%s %s" % (value, unit)
        model = metadata.get("version")
        model_text = "%s %s" % (scope.get("model"), model) if model else str(scope.get("model"))
        baseline = metadata.get("baseline")
        baseline_text = " with the %s baseline" % baseline if baseline else ""
        task = metadata.get("task")
        task_text = " for the %s task" % task if task else ""
        text = (
            "%s%s reports %s %s on the %s %s split%s under the %s."
            % (
                model_text,
                baseline_text,
                quantity,
                scope.get("metric"),
                scope.get("dataset"),
                scope.get("split"),
                task_text,
                scope.get("budget"),
            )
        )
        return text + tail

    def ingest_text(self, work_id, text):
        path = self.tmp / ("paper-" + uuid.uuid4().hex + ".html")
        path.write_text("<h1>Results</h1>\n<p>%s</p>" % text, encoding="utf-8", newline="")
        data = self.run_subprocess_ok(
            "ingest", "--work-id", work_id, "--input", str(path)
        )["data"]
        self.assertEqual(len(data["passages"]), 1)
        return data["passages"][0]

    def evidence_item(self, work_id, passage):
        return {
            "evidence_id": passage["passage_id"],
            "work_id": work_id,
            "version_id": passage["version_id"],
            "locator": passage["locator"],
            "content_sha256": passage["content_sha256"],
            "access_status": "accessible",
        }

    def add_claim(
        self,
        *,
        value=75,
        unit="%",
        scope=None,
        metadata=None,
        kind="author_report",
        proposition=None,
        work_id=None,
        passage=None,
        verdict="supported",
        evidence_ids=None,
        fields_extra=None,
        omit_default_fields=False,
        text=None,
        title=None,
    ):
        """Ingest one synthetic passage, verify one claim through T15 and return ids."""
        if work_id is None:
            work_id = self.seed_work(title)
        scope_full = {**DEFAULT_SCOPE, **(scope or {})}
        if not scope or "unit" not in scope:
            scope_full["unit"] = unit
        metadata_full = {**DEFAULT_METADATA, **(metadata or {})}
        if passage is None:
            passage = self.ingest_text(
                work_id,
                text
                if text is not None
                else self.result_text(
                    value, scope_full.get("unit"), scope=scope_full, metadata=metadata_full
                ),
            )
        if evidence_ids is None:
            evidence_ids = [passage["passage_id"]]
        fields = []
        if not omit_default_fields:
            fields.append(
                {
                    "name": scope_full.get("metric") or "result",
                    "value": value,
                    "evidence_ids": list(evidence_ids),
                    "status": "reported" if evidence_ids else "not_reported",
                }
            )
            for name in ("version", "baseline", "task"):
                item = metadata_full.get(name)
                if item is not None and evidence_ids:
                    fields.append(
                        {
                            "name": name,
                            "value": item,
                            "evidence_ids": list(evidence_ids),
                            "status": "reported",
                        }
                    )
        if fields_extra:
            fields.extend(fields_extra)
        if proposition is None:
            proposition = "%s reports %s %s %s on %s %s." % (
                scope_full.get("model"),
                value,
                scope_full.get("unit") or "",
                scope_full.get("metric"),
                scope_full.get("dataset"),
                scope_full.get("split"),
            )
        claim = {
            "claim_id": "c-" + uuid.uuid4().hex,
            "kind": kind,
            "proposition": proposition,
            "scope": scope_full,
            "fields": fields,
            "evidence_ids": list(evidence_ids),
            "assessment": "unverified",
        }
        request = {
            "schema_version": "1.0",
            "work_id": work_id,
            "claim": claim,
            "evidence": [self.evidence_item(work_id, passage)] if evidence_ids else [],
        }
        path = self.tmp / ("request-" + uuid.uuid4().hex + ".json")
        path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        argv = ["--db", str(self.db), "verify-claim", "--input", str(path)]
        provider = None
        if evidence_ids and verdict is not None:
            relations = []
            for evidence_id in evidence_ids:
                relations.append(
                    {
                        "evidence_id": evidence_id,
                        "relation": verdict,
                        "reason": "Scripted T15 verifier fixture: " + verdict + ".",
                    }
                )
            provider = FakeJsonProvider([{"relations": relations}])
        if provider is None:
            code, payload, raw = run_cli(argv)
        else:
            with mock.patch(
                "arle.commands.verify_claim.build_verifier_provider",
                return_value=provider,
            ):
                code, payload, raw = run_cli(argv)
        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [], msg=raw.decode("utf-8"))
        data = payload["data"]
        return {
            "claim_id": data["claim"]["claim_id"],
            "work_id": work_id,
            "evidence_id": passage["passage_id"] if passage else None,
            "passage": passage,
            "assessment": data["claim"]["assessment"],
            "claim": data["claim"],
        }

    # --- comparison helpers ----------------------------------------------
    def compare(self, claims, question=QUESTION):
        payload = self.run_cli_ok(
            "compare",
            "--claims",
            *[item["claim_id"] if isinstance(item, dict) else item for item in claims],
            "--question",
            question,
        )
        return payload["data"]

    def pair(self, data, left_id, right_id):
        wanted = {left_id, right_id}
        matches = [item for item in data["comparisons"] if set(item["claim_ids"]) == wanted]
        self.assertEqual(len(matches), 1, msg=json.dumps(data["comparisons"], ensure_ascii=False))
        return matches[0]

    def row(self, data, claim_id):
        return next(item for item in data["matrix"]["rows"] if item["claim_id"] == claim_id)


class CompareCoreTests(CompareTestBase):
    def test_percent_and_proportion_are_converted_to_a_correct_delta(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.62, unit="proportion")
        data = self.compare([first, second])

        self.assertEqual(len(data["comparisons"]), 1)
        comparison = data["comparisons"][0]
        self.assertTrue(comparison["comparable"])
        self.assertTrue(comparison["conflict"])
        self.assertEqual(comparison["reasons"], [])
        results = {item["claim_id"]: item for item in comparison["results"]}
        self.assertEqual(results[first["claim_id"]]["normalized_value"], 0.75)
        self.assertEqual(results[first["claim_id"]]["normalized_unit"], "proportion")
        self.assertEqual(results[second["claim_id"]]["normalized_value"], 0.62)
        self.assertEqual(results[second["claim_id"]]["normalized_unit"], "proportion")
        # Original values and units are preserved for review.
        self.assertEqual(results[first["claim_id"]]["value"], 75)
        self.assertEqual(results[first["claim_id"]]["unit"], "%")
        self.assertEqual(results[second["claim_id"]]["value"], 0.62)
        self.assertEqual(results[second["claim_id"]]["unit"], "proportion")
        self.assertEqual(len(comparison["deltas"]), 1)
        delta = comparison["deltas"][0]
        from_id = delta["from_claim_id"]
        to_id = delta["to_claim_id"]
        expected = results[to_id]["normalized_value"] - results[from_id]["normalized_value"]
        self.assertAlmostEqual(delta["delta"], expected)
        self.assertEqual(delta["unit"], "proportion")
        self.assertAlmostEqual(delta["delta_percentage_points"], expected * 100)
        self.assertAlmostEqual(abs(delta["delta"]), 0.13)
        self.assertTrue(set(delta["evidence_ids"]).issubset(
            {first["evidence_id"], second["evidence_id"]}
        ))

    def test_equal_value_in_percent_and_proportion_is_consistent(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.75, unit="proportion")
        data = self.compare([first, second])
        comparison = data["comparisons"][0]
        self.assertTrue(comparison["comparable"])
        self.assertFalse(comparison["conflict"])
        self.assertEqual([item["delta"] for item in comparison["deltas"]], [0.0])
        self.assertEqual(data["comparison_groups"][0]["status"], "consistent")
        self.assertEqual(data["conflicts"], [])

    def test_same_arbitrary_unit_supports_delta_without_conversion(self):
        first = self.add_claim(value=10, unit="ms", scope={"metric": "latency"})
        second = self.add_claim(value=15, unit="ms", scope={"metric": "latency"})
        data = self.compare([first, second])
        comparison = data["comparisons"][0]
        self.assertTrue(comparison["comparable"])
        self.assertTrue(comparison["conflict"])
        delta = comparison["deltas"][0]
        self.assertEqual(delta["unit"], "ms")
        self.assertAlmostEqual(abs(delta["delta"]), 5.0)
        self.assertIsNone(delta["delta_percentage_points"])

    def test_dimension_mismatch_makes_every_pair_incomparable(self):
        base = self.add_claim(value=75, unit="%")
        cases = [
            ({"dataset": "OtherBench"}, "dataset"),
            ({"split": "dev"}, "split"),
            ({"metric": "f1"}, "metric"),
            ({"budget": "2048-token budget"}, "budget"),
            ({"model": "OtherLM"}, "model"),
        ]
        for overrides, dimension in cases:
            with self.subTest(dimension=dimension):
                other = self.add_claim(value=75, unit="%", scope=overrides)
                data = self.compare([base, other])
                comparison = data["comparisons"][0]
                self.assertFalse(comparison["comparable"])
                self.assertFalse(comparison["conflict"])
                self.assertEqual(comparison["deltas"], [])
                self.assertTrue(
                    any(
                        reason["code"] == "dimension_mismatch"
                        and reason["dimension"] == dimension
                        for reason in comparison["reasons"]
                    ),
                    msg=comparison["reasons"],
                )
        for field_name, field_value in (
            ("version", "v2"),
            ("baseline", "full fine-tuning"),
            ("task", "summarization"),
        ):
            with self.subTest(dimension=field_name):
                other = self.add_claim(value=75, unit="%", metadata={field_name: field_value})
                data = self.compare([base, other])
                comparison = data["comparisons"][0]
                self.assertFalse(comparison["comparable"])
                self.assertTrue(
                    any(
                        reason["code"] == "dimension_mismatch"
                        and reason["dimension"] == field_name
                        for reason in comparison["reasons"]
                    ),
                    msg=comparison["reasons"],
                )

    def test_incompatible_units_are_incomparable(self):
        base = self.add_claim(value=75, unit="%")
        other = self.add_claim(value=75, unit="ms")
        data = self.compare([base, other])
        comparison = data["comparisons"][0]
        self.assertFalse(comparison["comparable"])
        self.assertEqual(comparison["deltas"], [])
        self.assertTrue(
            any(
                reason["code"] == "dimension_mismatch"
                and reason["dimension"] == "unit"
                for reason in comparison["reasons"]
            ),
            msg=comparison["reasons"],
        )

    def test_missing_fields_make_pairs_incomparable(self):
        base = self.add_claim(value=75, unit="%")
        missing_scope = [
            ({"split": None}, None, "split"),
            ({"budget": None}, None, "budget"),
            (None, {"baseline": None}, "baseline"),
            (None, {"version": None}, "version"),
            (None, {"task": None}, "task"),
        ]
        for scope_override, metadata_override, dimension in missing_scope:
            with self.subTest(dimension=dimension):
                other = self.add_claim(
                    value=75,
                    unit="%",
                    scope=scope_override,
                    metadata=metadata_override,
                )
                data = self.compare([base, other])
                comparison = data["comparisons"][0]
                self.assertFalse(comparison["comparable"])
                self.assertEqual(comparison["deltas"], [])
                self.assertTrue(
                    any(
                        reason["code"] == "missing_dimension"
                        and reason["dimension"] == dimension
                        and other["claim_id"] in reason["claim_ids"]
                        for reason in comparison["reasons"]
                    ),
                    msg=comparison["reasons"],
                )
                self.assertIn(dimension, self.row(data, other["claim_id"])["missing_dimensions"])
                self.assertTrue(
                    any(
                        gap["code"] == "missing_dimension"
                        and gap["claim_id"] == other["claim_id"]
                        and gap["dimension"] == dimension
                        for gap in data["gaps"]
                    )
                )
        missing_unit = self.add_claim(value=75, unit=None)
        data = self.compare([base, missing_unit])
        comparison = data["comparisons"][0]
        self.assertFalse(comparison["comparable"])
        self.assertTrue(
            any(
                reason["code"] == "missing_dimension"
                and reason["dimension"] == "unit"
                for reason in comparison["reasons"]
            ),
            msg=comparison["reasons"],
        )

    def test_conflicting_results_are_all_preserved_without_averaging(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.62, unit="proportion")
        third = self.add_claim(value=80, unit="%")
        data = self.compare([first, second, third])
        self.assertEqual(len(data["comparisons"]), 3)
        self.assertEqual(len(data["comparison_groups"]), 1)
        group = data["comparison_groups"][0]
        self.assertEqual(group["status"], "conflict")
        self.assertEqual(set(group["claim_ids"]), {first["claim_id"], second["claim_id"], third["claim_id"]})
        self.assertEqual(len(data["conflicts"]), 1)
        conflict = data["conflicts"][0]
        by_id = {item["claim_id"]: item for item in conflict["results"]}
        self.assertEqual(by_id[first["claim_id"]]["value"], 75)
        self.assertEqual(by_id[second["claim_id"]]["value"], 0.62)
        self.assertEqual(by_id[third["claim_id"]]["value"], 80)
        self.assertEqual(by_id[first["claim_id"]]["unit"], "%")
        self.assertEqual(by_id[second["claim_id"]]["unit"], "proportion")
        normalized = {key: item["normalized_value"] for key, item in by_id.items()}
        for comparison in data["comparisons"]:
            self.assertTrue(comparison["comparable"])
            self.assertTrue(comparison["conflict"])
            for delta in comparison["deltas"]:
                expected = normalized[delta["to_claim_id"]] - normalized[delta["from_claim_id"]]
                self.assertAlmostEqual(delta["delta"], expected)
        self.assertEqual(conflict["status"], "unresolved")
        self.assertNotIn("average", conflict)
        self.assertNotIn("mean", conflict)
        self.assertEqual(len(conflict["deltas"]), 3)

    def test_single_claim_does_not_force_a_comparison_or_delta(self):
        only = self.add_claim(value=75, unit="%")
        data = self.compare([only])
        self.assertEqual(data["comparisons"], [])
        self.assertEqual(data["comparison_groups"], [])
        self.assertEqual(data["conflicts"], [])
        self.assertEqual([item["value"] for item in data["matrix"]["rows"]], [75])
        self.assertTrue(any(gap["code"] == "no_comparable_pair" for gap in data["gaps"]))
        self.assertEqual(data["synthesis"]["status"], "no_comparable_claims")
        self.assertTrue(any(item["inference"] is False for item in data["synthesis"]["statements"]))

    def test_every_matrix_cell_carries_its_evidence_ids(self):
        claim = self.add_claim(value=75, unit="%")
        data = self.compare([claim])
        row = self.row(data, claim["claim_id"])
        self.assertEqual(row["role"], "evidence_claim")
        self.assertTrue(row["verified"])
        for dimension in data["dimensions"]:
            self.assertEqual(row["cells"][dimension]["evidence_ids"], [claim["evidence_id"]])
        self.assertEqual(row["cells"]["result"]["evidence_ids"], [claim["evidence_id"]])
        self.assertEqual(row["cells"]["result"]["value"], 75)
        self.assertEqual(row["cells"]["result"]["unit"], "%")
        self.assertEqual(row["cells"]["result"]["normalized_value"], 0.75)
        self.assertEqual(row["cells"]["result"]["normalized_unit"], "proportion")
        self.assertEqual(row["evidence_ids"], [claim["evidence_id"]])
        mandatory = {
            "claim_id",
            "work_id",
            "work_title",
            "kind",
            "role",
            "proposition",
            "assessment",
            "recorded_assessment",
            "assessment_reason",
            "verified",
            "evidence_ids",
            "alignment",
            "missing_dimensions",
            "result",
            "result_status",
            "cells",
            "fields",
        }
        self.assertTrue(mandatory.issubset(row), msg=sorted(mandatory - set(row)))
        self.assertEqual(data["matrix"]["columns"], list(data["dimensions"]) + ["result"])
        self.assertEqual(data["dimensions"], [
            "dataset", "split", "metric", "unit", "budget", "model",
            "version", "baseline", "task",
        ])


class EvidenceStateTests(CompareTestBase):
    def test_inference_claim_is_labelled_and_excluded_from_comparison(self):
        observed = self.add_claim(value=75, unit="%")
        inference = self.add_claim(
            value=75,
            unit="%",
            kind="inference",
            proposition="SyntheticLM will likely transfer to unseen benchmarks.",
        )
        hypothesis = self.add_claim(
            value=75,
            unit="%",
            kind="hypothesis",
            proposition="An unverified hypothesis about transfer.",
        )
        data = self.compare([observed, inference, hypothesis])
        self.assertEqual(data["comparisons"], [])
        self.assertEqual(data["comparison_groups"], [])
        self.assertEqual(data["conflicts"], [])
        inference_ids = {inference["claim_id"], hypothesis["claim_id"]}
        self.assertEqual({item["claim_id"] for item in data["inferences"]}, inference_ids)
        for claim in (inference, hypothesis):
            row = self.row(data, claim["claim_id"])
            self.assertEqual(row["role"], "inference")
            self.assertEqual(row["kind"], claim["claim"]["kind"])
        inference_statements = [
            item for item in data["synthesis"]["statements"] if item["inference"] is True
        ]
        self.assertEqual(
            {claim_id for item in inference_statements for claim_id in item["claim_ids"]},
            inference_ids,
        )
        for statement in inference_statements:
            self.assertIn("inference", statement["type"])
        self.assertNotIn(inference["claim_id"], json.dumps(data["comparisons"]))
        self.assertNotIn(hypothesis["claim_id"], json.dumps(data["comparisons"]))

    def test_counter_evidence_and_insufficient_assessment_are_preserved(self):
        supported = self.add_claim(value=75, unit="%")
        contradicted = self.add_claim(
            value=70,
            unit="%",
            verdict="contradicted",
            proposition="SyntheticLM reports 70% accuracy on MiniBench test.",
        )
        insufficient = self.add_claim(value=72, unit="%", verdict=None)
        data = self.compare([supported, contradicted, insufficient])

        counter = {item["claim_id"]: item for item in data["counter_evidence"]}
        self.assertIn(contradicted["claim_id"], counter)
        item = counter[contradicted["claim_id"]]
        self.assertEqual(item["assessment"], "contradicted")
        self.assertTrue(
            any(
                relation["relation"] == "contradicted"
                for relation in item["contradicted_evidence"]
            )
        )
        self.assertEqual(
            item["evidence_ids"], [contradicted["evidence_id"]]
        )
        insufficient_by_id = {
            entry["claim_id"]: entry for entry in data["insufficient_evidence"]
        }
        self.assertIn(insufficient["claim_id"], insufficient_by_id)
        self.assertEqual(insufficient_by_id[insufficient["claim_id"]]["assessment"], "insufficient")
        self.assertFalse(self.row(data, contradicted["claim_id"])["verified"])
        self.assertFalse(self.row(data, insufficient["claim_id"])["verified"])
        self.assertTrue(self.row(data, supported["claim_id"])["verified"])
        self.assertTrue(
            any(
                gap["code"] == "insufficient_evidence"
                and gap["claim_id"] == insufficient["claim_id"]
                for gap in data["gaps"]
            )
        )

    def test_no_evidence_claim_is_never_verified_even_if_db_assessment_says_supported(self):
        claim = self.add_claim(
            value=75,
            unit="%",
            omit_default_fields=True,
            evidence_ids=[],
            proposition="SyntheticLM has a claim without any cited evidence.",
        )
        self.assertEqual(claim["assessment"], "unverified")
        # Simulate an inconsistent writer/tampered database row: the comparison
        # layer must still refuse to label a no-evidence claim as verified.
        connection = sqlite3.connect(str(self.db))
        try:
            connection.execute(
                "UPDATE claims SET assessment = 'supported' WHERE claim_id = ?",
                (claim["claim_id"],),
            )
            connection.commit()
        finally:
            connection.close()
        data = self.compare([claim])
        row = self.row(data, claim["claim_id"])
        self.assertEqual(row["recorded_assessment"], "supported")
        self.assertEqual(row["assessment"], "unverified")
        self.assertFalse(row["verified"])
        self.assertEqual(row["evidence_ids"], [])
        self.assertIn(
            claim["claim_id"],
            {item["claim_id"] for item in data["insufficient_evidence"]},
        )
        self.assertTrue(
            any(
                gap["code"] == "missing_evidence" and gap["claim_id"] == claim["claim_id"]
                for gap in data["gaps"]
            )
        )
        self.assertNotIn("verified=true", data["markdown"].lower())

    def test_missing_and_ambiguous_result_fields_do_not_produce_a_delta(self):
        complete = self.add_claim(value=75, unit="%")
        missing = self.add_claim(value=75, unit="%", omit_default_fields=True)
        ambiguous = self.add_claim(value=75, unit="%")
        # Add a second reported numeric field with valid evidence to exercise
        # the ambiguous result selector without bypassing T15 request validation.
        connection = sqlite3.connect(str(self.db))
        try:
            stored = connection.execute(
                "SELECT fields FROM claims WHERE claim_id = ?", (ambiguous["claim_id"],)
            ).fetchone()[0]
            fields = json.loads(stored)
            fields[0]["name"] = "score_a"
            fields.append(
                {
                    "name": "secondary_score",
                    "value": 0.5,
                    "evidence_ids": [ambiguous["evidence_id"]],
                    "status": "reported",
                }
            )
            connection.execute(
                "UPDATE claims SET fields = ? WHERE claim_id = ?",
                (json.dumps(fields), ambiguous["claim_id"]),
            )
            connection.commit()
        finally:
            connection.close()
        data = self.compare([complete, missing, ambiguous])
        for item in (missing, ambiguous):
            comparison = self.pair(data, complete["claim_id"], item["claim_id"])
            self.assertFalse(comparison["comparable"])
            self.assertEqual(comparison["deltas"], [])
            self.assertTrue(
                any(reason["code"] in {"missing_result", "ambiguous_result"}
                    for reason in comparison["reasons"]),
                msg=comparison["reasons"],
            )
        self.assertEqual(self.row(data, missing["claim_id"])["result_status"], "missing_result")
        self.assertEqual(self.row(data, ambiguous["claim_id"])["result_status"], "ambiguous_result")


class SynthesisAndRenderingTests(CompareTestBase):
    def test_conditional_synthesis_and_markdown_include_evidence_and_conditions(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.62, unit="proportion")
        question = "  SyntheticLM 在 MiniBench 上是否一致？  "
        data = self.compare([first, second], question=question)
        self.assertEqual(data["question"], question.strip())
        self.assertEqual(data["contract_version"], "arle-compare-v1")
        self.assertEqual(data["synthesis"]["question"], question.strip())
        self.assertEqual(data["synthesis"]["status"], "conditional_conflict")
        statements = data["synthesis"]["statements"]
        conflict_statements = [
            item for item in statements if item["type"] == "conditional_conflict"
        ]
        self.assertEqual(len(conflict_statements), 1)
        statement = conflict_statements[0]
        self.assertIn("Conditional on", statement["text"])
        self.assertEqual(statement["conditions"]["dataset"], "MiniBench")
        self.assertEqual(statement["conditions"]["split"], "test")
        self.assertEqual(statement["conditions"]["budget"], "1024-token budget")
        self.assertEqual(statement["conditions"]["model"], "SyntheticLM")
        self.assertEqual(set(statement["claim_ids"]), {first["claim_id"], second["claim_id"]})
        self.assertTrue(
            {first["evidence_id"], second["evidence_id"]}.issubset(set(statement["evidence_ids"]))
        )
        self.assertFalse(statement["inference"])
        self.assertTrue(data["synthesis"]["limitations"])
        self.assertTrue(any("average" in item for item in data["synthesis"]["limitations"]))

        markdown = data["markdown"]
        self.assertIn("# Conditional comparison", markdown)
        self.assertIn(question.strip(), markdown)
        self.assertIn("## Comparison matrix", markdown)
        self.assertIn("## Conditional synthesis", markdown)
        self.assertIn("## Conflicts", markdown)
        self.assertIn("## Limitations", markdown)
        for evidence_id in (first["evidence_id"], second["evidence_id"]):
            self.assertTrue(markdown.count(evidence_id) >= 2, evidence_id)
        # A matrix row line carries both the cell value and its evidence id.
        matrix_lines = [line for line in markdown.splitlines() if "| MiniBench" in line]
        self.assertEqual(len(matrix_lines), 2)
        for line in matrix_lines:
            self.assertIn("ev:", line)
            self.assertIn(first["evidence_id"] if "75%" in line else second["evidence_id"], line)

    def test_report_is_deterministic_and_independent_of_claim_argument_order(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.62, unit="proportion")
        third = self.add_claim(value=80, unit="%")
        forward = self.compare([first, second, third], question=QUESTION)
        reverse = self.compare([third, second, first], question=QUESTION)
        self.assertEqual(
            json.dumps(forward, sort_keys=True, ensure_ascii=False),
            json.dumps(reverse, sort_keys=True, ensure_ascii=False),
        )
        self.assertEqual(
            [item["claim_id"] for item in forward["matrix"]["rows"]],
            sorted(item["claim_id"] for item in forward["matrix"]["rows"]),
        )

    def test_incomparable_reasons_and_gaps_appear_in_markdown(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=75, unit="%", scope={"budget": "2048-token budget"})
        data = self.compare([first, second])
        comparison = data["comparisons"][0]
        self.assertFalse(comparison["comparable"])
        self.assertTrue(any(reason["dimension"] == "budget" for reason in comparison["reasons"]))
        self.assertIn("## Incomparable comparisons", data["markdown"])
        self.assertIn("budget", data["markdown"])
        self.assertTrue(any(gap["code"] == "no_comparable_pair" for gap in data["gaps"]))
        self.assertEqual(data["synthesis"]["status"], "no_comparable_claims")
        self.assertTrue(any(item["type"] == "gap" for item in data["synthesis"]["statements"]))


class CommandContractTests(CompareTestBase):
    def test_cli_help_lists_compare(self):
        proc = self.run_subprocess("--help")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("compare", proc.stdout)

    def test_claims_accept_space_comma_and_repeated_forms(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.62, unit="proportion")
        question = QUESTION
        space = self.run_subprocess_ok(
            "compare", "--claims", first["claim_id"], second["claim_id"], "--question", question
        )
        comma = self.run_subprocess_ok(
            "compare", "--claims", first["claim_id"] + "," + second["claim_id"], "--question", question
        )
        repeated = self.run_subprocess_ok(
            "compare", "--claims", first["claim_id"], "--claims", second["claim_id"], "--question", question
        )
        self.assertEqual(len(space["data"]["matrix"]["rows"]), 2)
        self.assertEqual(
            json.dumps(space["data"], sort_keys=True),
            json.dumps(comma["data"], sort_keys=True),
        )
        self.assertEqual(
            json.dumps(space["data"], sort_keys=True),
            json.dumps(repeated["data"], sort_keys=True),
        )

    def test_unknown_claim_returns_the_t06_claim_not_found_envelope(self):
        unknown = str(uuid.uuid4())
        code, payload, raw = run_cli(
            ["--db", str(self.db), "compare", "--claims", unknown, "--question", QUESTION]
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["errors"][0]["code"], "claim_not_found")
        self.assertEqual(payload["errors"][0]["message"].strip() != "", True)

    def test_empty_question_and_empty_claim_list_use_stable_errors(self):
        claim = self.add_claim(value=75, unit="%")
        code, payload, _raw = run_cli(
            ["--db", str(self.db), "compare", "--claims", claim["claim_id"], "--question", "   "]
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["errors"][0]["code"], "invalid_question")
        code, payload, _raw = run_cli(
            ["--db", str(self.db), "compare", "--claims", "", "--question", QUESTION]
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["errors"][0]["code"], "invalid_claims")

    def test_missing_required_arguments_are_usage_errors(self):
        claim = self.add_claim(value=75, unit="%")
        for argv in (
            ["compare", "--claims", claim["claim_id"]],
            ["compare", "--question", QUESTION],
            ["compare", "--claims"],
        ):
            code, payload, _raw = run_cli(["--db", str(self.db), *argv])
            self.assertEqual(code, 1, msg=argv)
            self.assertEqual(payload["errors"][0]["code"], "usage_error", msg=argv)

    def test_compare_is_read_only_for_the_database_and_working_directory(self):
        first = self.add_claim(value=75, unit="%")
        second = self.add_claim(value=0.62, unit="proportion")
        before_bytes = self.db.read_bytes()
        before_files = {
            str(path.relative_to(self.tmp)) for path in self.tmp.rglob("*")
        }
        self.compare([first, second])
        after_bytes = self.db.read_bytes()
        after_files = {
            str(path.relative_to(self.tmp)) for path in self.tmp.rglob("*")
        }
        self.assertEqual(before_bytes, after_bytes)
        self.assertEqual(before_files, after_files)


class ThreePaperComparisonDemoTests(CompareTestBase):
    """A complete synthetic three-paper demo exercising every T16 output."""

    def test_three_paper_demo_reports_conditional_conflict_deltas_and_gaps(self):
        paper_a = self.seed_work("SyntheticLM Accuracy Study")
        paper_b = self.seed_work("SyntheticLM Replication")
        paper_c = self.seed_work("SyntheticLM at Scale")

        a = self.add_claim(
            work_id=paper_a,
            value=75,
            unit="%",
            proposition="SyntheticLM reaches 75% accuracy on MiniBench test.",
        )
        b = self.add_claim(
            work_id=paper_b,
            value=0.62,
            unit="proportion",
            proposition="SyntheticLM reports a proportion of 0.62 accuracy on MiniBench test.",
        )
        c = self.add_claim(
            work_id=paper_c,
            value=80,
            unit="%",
            proposition="SyntheticLM reaches 80% accuracy on MiniBench test.",
        )
        other_budget = self.add_claim(
            work_id=paper_b,
            value=66,
            unit="%",
            scope={"budget": "2048-token budget"},
            proposition="With a 2048-token budget SyntheticLM reaches 66% accuracy on MiniBench test.",
        )
        inference = self.add_claim(
            work_id=paper_c,
            value=80,
            unit="%",
            kind="inference",
            proposition="SyntheticLM will likely transfer to unseen benchmarks.",
        )
        insufficient = self.add_claim(
            work_id=paper_c,
            value=80,
            unit="%",
            omit_default_fields=True,
            verdict=None,
            proposition="SyntheticLM's variance has not been reported.",
        )
        contradicted = self.add_claim(
            work_id=paper_b,
            value=60,
            unit="%",
            verdict="contradicted",
            proposition="A replication contradicts the reported 60% accuracy for SyntheticLM.",
        )
        claims = [a, b, c, other_budget, inference, insufficient, contradicted]
        payload = self.run_subprocess_ok(
            "compare",
            "--claims",
            *[item["claim_id"] for item in claims],
            "--question",
            "What accuracy does SyntheticLM report on MiniBench test, and where do the papers disagree?",
        )
        data = payload["data"]
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(len(data["matrix"]["rows"]), 7)
        self.assertEqual({item["work_id"] for item in data["matrix"]["rows"]}, {paper_a, paper_b, paper_c})
        self.assertEqual(len({item["work_id"] for item in data["matrix"]["rows"]}), 3)

        # A, B and C are comparable after deterministic %/proportion conversion.
        normalized = {
            a["claim_id"]: 0.75,
            b["claim_id"]: 0.62,
            c["claim_id"]: 0.80,
            contradicted["claim_id"]: 0.60,
        }
        for claim in (b, c, contradicted):
            other = self.pair(data, a["claim_id"], claim["claim_id"])
            self.assertTrue(other["comparable"], msg=other["reasons"])
            self.assertTrue(other["conflict"])
            for delta in other["deltas"]:
                expected = normalized[delta["to_claim_id"]] - normalized[delta["from_claim_id"]]
                self.assertAlmostEqual(delta["delta"], expected)
        self.assertAlmostEqual(
            self.pair(data, a["claim_id"], b["claim_id"])["deltas"][0]["delta"],
            normalized[self.pair(data, a["claim_id"], b["claim_id"])["deltas"][0]["to_claim_id"]]
            - normalized[self.pair(data, a["claim_id"], b["claim_id"])["deltas"][0]["from_claim_id"]],
        )
        self.assertTrue(data["conflicts"])
        self.assertTrue(data["comparison_groups"])
        self.assertTrue(any(group["status"] == "conflict" for group in data["comparison_groups"]))
        raw_values = {
            item["claim_id"]: (item["value"], item["unit"])
            for item in data["conflicts"][0]["results"]
        }
        for claim in (a, b, c, contradicted):
            self.assertIn(claim["claim_id"], raw_values)
        self.assertEqual(raw_values[a["claim_id"]], (75, "%"))
        self.assertEqual(raw_values[b["claim_id"]], (0.62, "proportion"))

        # The different budget is explicitly incomparable and never pooled.
        other = self.pair(data, a["claim_id"], other_budget["claim_id"])
        self.assertFalse(other["comparable"])
        self.assertEqual(other["deltas"], [])
        self.assertTrue(
            any(
                reason["code"] == "dimension_mismatch" and reason["dimension"] == "budget"
                for reason in other["reasons"]
            )
        )
        self.assertEqual(self.row(data, other_budget["claim_id"])["result"]["value"], 66)

        # Inferences, insufficient retrieval and counter-evidence stay separate.
        self.assertEqual([item["claim_id"] for item in data["inferences"]], [inference["claim_id"]])
        self.assertIn(insufficient["claim_id"], {item["claim_id"] for item in data["insufficient_evidence"]})
        self.assertIn(contradicted["claim_id"], {item["claim_id"] for item in data["counter_evidence"]})
        self.assertFalse(self.row(data, insufficient["claim_id"])["verified"])
        self.assertFalse(self.row(data, contradicted["claim_id"])["verified"])
        self.assertTrue(self.row(data, a["claim_id"])["verified"])

        markdown = data["markdown"]
        for title in ("SyntheticLM Accuracy Study", "SyntheticLM Replication", "SyntheticLM at Scale"):
            self.assertIn(title, markdown)
        self.assertIn("## Comparison matrix", markdown)
        self.assertIn("## Conditional synthesis", markdown)
        self.assertIn("## Conflicts", markdown)
        self.assertIn("## Incomparable comparisons", markdown)
        self.assertIn("## Inference", markdown)
        for claim in (a, b, c):
            self.assertIn(claim["evidence_id"], markdown)


if __name__ == "__main__":
    unittest.main()
