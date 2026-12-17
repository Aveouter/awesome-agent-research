"""Offline TDD tests for the T23 ARLE benchmark runner and metric baseline."""
from __future__ import annotations

import hashlib
import json
import math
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
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from arle.eval import metrics, runner


class RetrievalMetricTests(unittest.TestCase):
    def test_recall_mrr_ndcg_match_hand_computed_ranking(self):
        ranked = ["a", "b", "c"]
        relevant = {"b", "d"}
        self.assertEqual(metrics.recall_at_k(ranked, relevant, 1), 0.0)
        self.assertEqual(metrics.recall_at_k(ranked, relevant, 2), 0.5)
        self.assertEqual(metrics.recall_at_k(ranked, relevant, 3), 0.5)
        self.assertEqual(metrics.recall_at_k(ranked, relevant, 10), 0.5)
        self.assertEqual(metrics.mrr(ranked, relevant), 0.5)
        self.assertEqual(metrics.ndcg_at_k(ranked, relevant, 1), 0.0)
        expected_ndcg_at_2 = (1 / math.log2(3)) / (1 + 1 / math.log2(3))
        self.assertAlmostEqual(metrics.ndcg_at_k(ranked, relevant, 2), expected_ndcg_at_2)
        self.assertAlmostEqual(metrics.ndcg_at_k(ranked, relevant, 3), expected_ndcg_at_2)

    def test_retrieval_metrics_are_na_with_empty_gold(self):
        ranked = ["a", "b"]
        self.assertIsNone(metrics.recall_at_k(ranked, set(), 5))
        self.assertIsNone(metrics.mrr(ranked, set()))
        self.assertIsNone(metrics.ndcg_at_k(ranked, set(), 5))

class ExactMatchTests(unittest.TestCase):
    def test_exact_match_normalizes_case_unicode_punctuation_and_whitespace(self):
        self.assertEqual(metrics.exact_match("  Agent   MEMORY! ", ["agent memory"]), 1.0)
        self.assertEqual(
            metrics.exact_match("agent planning", ["agent memory", "Agent Planning."]), 1.0
        )
        self.assertEqual(metrics.exact_match("\uff21\uff47\uff45\uff4e\uff54 memory", ["agent memory"]), 1.0)
        self.assertEqual(metrics.exact_match("agent memory", ["agent memory"]), 1.0)
        self.assertEqual(metrics.exact_match("agent memories", ["agent memory"]), 0.0)
        self.assertEqual(metrics.exact_match(None, ["agent memory"]), 0.0)
        self.assertIsNone(metrics.exact_match("anything", []))


class CitationMetricTests(unittest.TestCase):
    def test_citation_precision_recall_f1_match_hand_counts(self):
        predicted = ["d1", "d2", "d9"]
        gold = ["d1", "d3"]
        self.assertAlmostEqual(metrics.citation_precision(predicted, gold), 1 / 3)
        self.assertEqual(metrics.citation_recall(predicted, gold), 0.5)
        self.assertAlmostEqual(metrics.citation_f1(predicted, gold), 0.4)
        self.assertEqual(metrics.citation_counts(predicted, gold), (1, 3, 2))

    def test_citation_zero_denominators_are_na(self):
        self.assertIsNone(metrics.citation_precision([], ["d1"]))
        self.assertEqual(metrics.citation_recall([], ["d1"]), 0.0)
        self.assertEqual(metrics.citation_f1([], ["d1"]), 0.0)
        self.assertEqual(metrics.citation_precision(["d1"], []), 0.0)
        self.assertIsNone(metrics.citation_recall(["d1"], []))
        self.assertIsNone(metrics.citation_f1(["d1"], []))
        self.assertIsNone(metrics.citation_precision([], []))
        self.assertIsNone(metrics.citation_recall([], []))
        self.assertIsNone(metrics.citation_f1([], []))


class CaseScoreAndAggregateTests(unittest.TestCase):
    K = (1, 2, 3)

    def case_a(self):
        gold = {"relevant_ids": ["a", "b"], "answers": ["x"], "citation_ids": ["a"]}
        output = {"ranked_ids": ["a", "c", "b"], "answer": "X", "citations": ["a", "q"]}
        return metrics.score_case(output, gold, self.K)

    def test_score_case_hand_computed_values_and_weights(self):
        score = self.case_a()
        self.assertEqual(score.values["recall@1"], 0.5)
        self.assertEqual(score.values["recall@2"], 0.5)
        self.assertEqual(score.values["recall@3"], 1.0)
        self.assertEqual(score.values["mrr"], 1.0)
        self.assertEqual(score.values["ndcg@1"], 1.0)
        self.assertAlmostEqual(score.values["ndcg@2"], 1 / (1 + 1 / math.log2(3)))
        self.assertAlmostEqual(
            score.values["ndcg@3"], (1 + 1 / math.log2(4)) / (1 + 1 / math.log2(3))
        )
        self.assertEqual(score.values["exact_match"], 1.0)
        self.assertAlmostEqual(score.values["citation_precision"], 0.5)
        self.assertEqual(score.values["citation_recall"], 1.0)
        self.assertAlmostEqual(score.values["citation_f1"], 2 / 3)
        self.assertEqual(score.weights["recall@1"], 1.0)
        self.assertEqual(score.weights["citation_precision"], 2.0)
        self.assertEqual(score.weights["citation_f1"], 3.0)

    def test_aggregate_weights_failed_and_empty_gold_cases_in_the_denominator(self):
        gold_a = {"relevant_ids": ["a", "b"], "answers": ["x"], "citation_ids": ["a"]}
        output_a = {"ranked_ids": ["a", "c", "b"], "answer": "X", "citations": ["a", "q"]}
        gold_b = {"relevant_ids": ["b"], "answers": [], "citation_ids": []}
        output_b = {"ranked_ids": ["a"], "answer": None, "citations": ["a"]}
        gold_c = {"relevant_ids": [], "answers": [], "citation_ids": []}
        output_c = {"ranked_ids": ["anything"], "answer": "anything", "citations": ["anything"]}
        gold_d = {"relevant_ids": ["a"], "answers": ["y"], "citation_ids": ["a"]}
        scores = [
            metrics.score_case(output_a, gold_a, self.K),
            metrics.score_case(output_b, gold_b, self.K),
            metrics.score_case(output_c, gold_c, self.K),
            metrics.score_case({}, gold_d, self.K),  # failed case: empty output
        ]
        aggregate = metrics.aggregate_scores(scores)
        self.assertAlmostEqual(aggregate["recall@1"], 0.5 / 3)
        self.assertAlmostEqual(aggregate["recall@3"], 1.0 / 3)
        self.assertAlmostEqual(aggregate["exact_match"], 0.5)
        # Predicted citation counts are the weights: (2 + 1 + 1) = 4, one true positive.
        self.assertAlmostEqual(aggregate["citation_precision"], 1 / 4)
        self.assertAlmostEqual(aggregate["citation_recall"], 0.5)
        self.assertAlmostEqual(aggregate["citation_f1"], 0.5)

    def test_empty_gold_cases_are_na_and_never_zero(self):
        score = metrics.score_case({}, {"relevant_ids": [], "answers": [], "citation_ids": []}, self.K)
        for name, value in score.values.items():
            self.assertIsNone(value, msg=name)
            self.assertEqual(score.weights[name], 0.0, msg=name)
        aggregate = metrics.aggregate_scores([score])
        self.assertTrue(all(value is None for value in aggregate.values()))


class BootstrapTests(unittest.TestCase):
    def test_resamples_are_seeded_and_reproducible(self):
        first = metrics.make_resamples(5, 20, 7)
        self.assertEqual(first, metrics.make_resamples(5, 20, 7))
        self.assertNotEqual(first, metrics.make_resamples(5, 20, 8))
        self.assertEqual(len(first), 20)
        self.assertTrue(all(len(sample) == 5 for sample in first))
        self.assertTrue(all(0 <= index < 5 for sample in first for index in sample))

    def test_bootstrap_ci_uses_resampled_weighted_means_and_is_seeded(self):
        values = [1.0, 0.0, 1.0, 0.0, 0.0]
        weights = [1.0, 1.0, 1.0, 1.0, 0.0]
        resamples = metrics.make_resamples(5, 200, 123)
        ci = metrics.bootstrap_ci(values, weights, resamples, 0.9)
        self.assertEqual(ci, metrics.bootstrap_ci(values, weights, resamples, 0.9))
        self.assertLessEqual(ci["low"], ci["high"])
        self.assertGreaterEqual(ci["low"], 0.0)
        self.assertLessEqual(ci["high"], 1.0)
        single = [resamples[0]]
        one = metrics.bootstrap_ci(values, weights, single, 0.9)
        expected = sum(values[i] * weights[i] for i in resamples[0]) / sum(
            weights[i] for i in resamples[0]
        )
        self.assertAlmostEqual(one["low"], expected)
        self.assertAlmostEqual(one["high"], expected)

    def test_empty_denominator_bootstrap_ci_is_na(self):
        resamples = metrics.make_resamples(3, 20, 1)
        self.assertIsNone(metrics.bootstrap_ci([None, None, None], [0.0, 0.0, 0.0], resamples))

    def test_paired_bootstrap_delta_uses_the_same_resamples_for_both_systems(self):
        a = [1.0, 0.0, 1.0, 0.0]
        b = [0.0, 0.0, 1.0, 0.0]
        weights = [1.0, 1.0, 1.0, 1.0]
        resamples = metrics.make_resamples(4, 80, 42)
        delta, ci = metrics.paired_bootstrap_ci(a, weights, b, weights, resamples, 0.9)
        self.assertEqual(delta, 0.25)
        self.assertEqual(
            (delta, ci),
            metrics.paired_bootstrap_ci(a, weights, b, weights, resamples, 0.9),
        )
        self.assertLessEqual(ci["low"], ci["high"])
        # With identical systems the paired difference is exactly zero in every resample.
        zero_delta, zero_ci = metrics.paired_bootstrap_ci(a, weights, a, weights, resamples, 0.9)
        self.assertEqual(zero_delta, 0.0)
        self.assertEqual(zero_ci, {"low": 0.0, "high": 0.0})
        self.assertIsNone(metrics.paired_bootstrap_ci(
            [None] * 4, [0.0] * 4, b, weights, resamples, 0.9
        )[0])


META = {
    "type": "benchmark",
    "schema_version": "1.0",
    "name": "t23-synthetic-fixture",
    "corpus_hash": "sha256:" + "1" * 64,
    "split": {"name": "fixture-dev", "hash": "sha256:" + "2" * 64},
    "seed": 1729,
    "budget": {"max_tokens": 4096, "max_cost_usd": 0.01, "max_latency_ms": 60000},
    "k_values": [1, 2, 3],
    "bootstrap": {"samples": 200, "confidence": 0.9, "seed": 7},
}

CASES = [
    {
        "type": "case",
        "case_id": "case-a",
        "query": "agent memory",
        "candidates": [
            {"id": "doc-a", "text": "agent memory systems"},
            {"id": "doc-b", "text": "protein folding"},
            {"id": "doc-c", "text": "agent planning"},
        ],
        "gold": {"relevant_ids": ["doc-a"], "answers": ["agent memory"], "citation_ids": ["doc-a"]},
    },
    {
        "type": "case",
        "case_id": "case-b",
        "query": "memory consolidation",
        "candidates": [
            {"id": "doc-b", "text": "memory consolidation in sleep"},
            {"id": "doc-c", "text": "agent planning"},
            {"id": "doc-a", "text": "agent memory systems"},
        ],
        "gold": {"relevant_ids": ["doc-a"], "answers": ["memory consolidation"], "citation_ids": ["doc-a"]},
    },
    {
        "type": "case",
        "case_id": "case-c",
        "query": "graph neural networks",
        "candidates": [{"id": "doc-c", "text": "unrelated text"}],
        "gold": {},
    },
    {
        "type": "case",
        "case_id": "case-d",
        "query": "quantum correction",
        "candidates": [{"id": "doc-a", "text": "agent memory systems"}],
        "gold": {"relevant_ids": ["doc-q"], "answers": ["quantum"], "citation_ids": ["doc-q"]},
    },
]


def jsonl(records):
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def _temporary_directory() -> Path:
    path = Path(tempfile.gettempdir()) / ("arle-t23-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


class DatasetLoaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = self.tmp / "dataset.jsonl"

    def write(self, records):
        self.path.write_text(jsonl(records), encoding="utf-8")
        return self.path

    def test_load_dataset_returns_frozen_metadata_and_cases(self):
        self.write([META, *CASES])
        dataset = runner.load_dataset(self.path)
        self.assertEqual(dataset.name, "t23-synthetic-fixture")
        self.assertEqual(dataset.corpus_hash, META["corpus_hash"])
        self.assertEqual(dataset.split_name, "fixture-dev")
        self.assertEqual(dataset.split_hash, META["split"]["hash"])
        self.assertEqual(dataset.seed, 1729)
        self.assertEqual(dataset.k_values, (1, 2, 3))
        self.assertEqual(dataset.budget, META["budget"])
        self.assertEqual(dataset.bootstrap_samples, 200)
        self.assertEqual(dataset.bootstrap_confidence, 0.9)
        self.assertEqual(dataset.bootstrap_seed, 7)
        self.assertEqual(dataset.sha256, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual([case["case_id"] for case in dataset.cases], ["case-a", "case-b", "case-c", "case-d"])
        self.assertEqual(dataset.cases[0]["gold"]["relevant_ids"], ["doc-a"])

    def test_dataset_loader_defaults_and_bom_are_accepted(self):
        meta = {key: value for key, value in META.items() if key not in {"k_values", "bootstrap", "budget"}}
        self.path.write_bytes(jsonl([meta, CASES[0]]).encode("utf-8-sig"))
        dataset = runner.load_dataset(self.path)
        self.assertEqual(dataset.k_values, (1, 5, 10))
        self.assertEqual(dataset.bootstrap_samples, 1000)
        self.assertEqual(dataset.bootstrap_confidence, 0.95)
        self.assertEqual(dataset.bootstrap_seed, 1729)
        self.assertEqual(dataset.budget, {"max_tokens": None, "max_cost_usd": None, "max_latency_ms": None})

    def test_dataset_loader_rejects_bad_input_with_stable_codes(self):
        from arle.errors import ArleError

        bad_inputs = {
            "missing metadata": [CASES[0]],
            "bad schema version": [{**META, "schema_version": "2.0"}, CASES[0]],
            "duplicate case id": [META, CASES[0], CASES[0]],
            "unknown gold field": [META, {**CASES[0], "gold": {"nope": []}}],
            "zero k": [META, CASES[0], {**CASES[0], "case_id": "x", "k_values": [1]}],
            "empty cases": [META],
            "missing corpus hash": [{k: v for k, v in META.items() if k != "corpus_hash"}, CASES[0]],
            "bad field type": [META, {**CASES[0], "query": 7}],
        }
        bad_inputs["zero k"] = [{**META, "k_values": [0]}, CASES[0]]
        for label, records in bad_inputs.items():
            with self.subTest(label=label):
                path = self.tmp / ("bad-" + uuid.uuid4().hex + ".jsonl")
                path.write_text(jsonl(records), encoding="utf-8")
                with self.assertRaises(ArleError) as caught:
                    runner.load_dataset(path)
                self.assertEqual(caught.exception.code, "invalid_dataset")
        bad_json = self.tmp / "not-json.jsonl"
        bad_json.write_text("{not json\n", encoding="utf-8")
        with self.assertRaises(ArleError) as caught:
            runner.load_dataset(bad_json)
        self.assertEqual(caught.exception.code, "invalid_dataset")
        with self.assertRaises(ArleError) as caught:
            runner.load_dataset(self.tmp / "does-not-exist.jsonl")
        self.assertEqual(caught.exception.code, "dataset_unreadable")


class LocalBaselineAndRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = self.tmp / "dataset.jsonl"
        self.path.write_text(jsonl([META, *CASES]), encoding="utf-8")
        self.dataset = runner.load_dataset(self.path)

    def test_local_baseline_ranks_candidates_by_lexical_overlap_deterministically(self):
        adapter = runner.get_system("local")
        profile = adapter.profile()
        self.assertEqual(profile["model_version"], "local-lexical-v1")
        self.assertIs(profile["network"], False)
        rank_script = [
            adapter.run(self.dataset.cases[index])["ranked_ids"] for index in range(4)
        ]
        self.assertEqual(
            rank_script,
            [
                ["doc-a", "doc-c", "doc-b"],
                ["doc-b", "doc-a", "doc-c"],
                ["doc-c"],
                ["doc-a"],
            ],
        )
        self.assertEqual(rank_script, [
            adapter.run(self.dataset.cases[index])["ranked_ids"] for index in range(4)
        ])

    def test_run_benchmark_reports_hand_computed_cases_and_aggregate(self):
        report = runner.run_benchmark(self.dataset, [("local", runner.get_system("local"))])
        self.assertEqual(report["report_version"], "1.0")
        meta = report["meta"]
        self.assertEqual(meta["dataset"], {
            "name": "t23-synthetic-fixture",
            "sha256": self.dataset.sha256,
            "cases": 4,
        })
        self.assertEqual(meta["corpus_hash"], META["corpus_hash"])
        self.assertEqual(meta["split"], {"name": "fixture-dev", "hash": META["split"]["hash"]})
        self.assertEqual(meta["seed"], 1729)
        self.assertEqual(meta["budget"], META["budget"])
        self.assertEqual(meta["k_values"], [1, 2, 3])
        self.assertEqual(meta["bootstrap"], {"samples": 200, "confidence": 0.9, "seed": 7})
        self.assertEqual(meta["protocol"], "arle.eval.SystemAdapter/1")
        self.assertEqual(report["comparisons"], [])

        system = report["systems"][0]
        self.assertEqual(system["name"], "local")
        self.assertEqual(system["model_version"], "local-lexical-v1")
        self.assertEqual(system["profile"]["name"], "local")
        cases = system["cases"]
        self.assertEqual([case["case_id"] for case in cases], ["case-a", "case-b", "case-c", "case-d"])
        self.assertEqual([case["status"] for case in cases], ["ok"] * 4)
        first = cases[0]
        self.assertEqual(first["output"]["ranked_ids"], ["doc-a", "doc-c", "doc-b"])
        self.assertEqual(first["metrics"]["recall@1"], 1.0)
        self.assertEqual(first["metrics"]["mrr"], 1.0)
        self.assertEqual(first["metrics"]["exact_match"], 0.0)
        self.assertIsNone(first["metrics"]["citation_precision"])
        self.assertEqual(first["na"], {"citation_precision": "zero_denominator"})
        second = cases[1]
        self.assertEqual(second["metrics"]["recall@1"], 0.0)
        self.assertEqual(second["metrics"]["recall@2"], 1.0)
        self.assertEqual(second["metrics"]["mrr"], 0.5)
        self.assertAlmostEqual(second["metrics"]["ndcg@2"], 1 / math.log2(3))
        self.assertTrue(all(value is None for value in cases[2]["metrics"].values()))
        self.assertEqual(cases[3]["metrics"]["recall@1"], 0.0)

        aggregate = system["aggregate"]
        self.assertEqual(aggregate["total_cases"], 4)
        self.assertEqual(aggregate["ok_cases"], 4)
        self.assertEqual(aggregate["failed_cases"], 0)
        metrics_map = aggregate["metrics"]
        self.assertAlmostEqual(metrics_map["recall@1"], 1 / 3)
        self.assertAlmostEqual(metrics_map["recall@2"], 2 / 3)
        self.assertEqual(metrics_map["mrr"], 0.5)
        self.assertAlmostEqual(metrics_map["ndcg@1"], 1 / 3)
        self.assertAlmostEqual(metrics_map["ndcg@2"], (1 + 1 / math.log2(3)) / 3)
        self.assertAlmostEqual(metrics_map["ndcg@3"], (1 + 1 / math.log2(3)) / 3)
        self.assertEqual(metrics_map["exact_match"], 0.0)
        self.assertIsNone(metrics_map["citation_precision"])
        self.assertEqual(aggregate["na"], {"citation_precision": "zero_denominator"})
        self.assertEqual(metrics_map["citation_recall"], 0.0)
        self.assertEqual(metrics_map["citation_f1"], 0.0)
        self.assertEqual(set(aggregate["ci"]), set(metrics_map))
        self.assertIsNone(aggregate["ci"]["citation_precision"])
        self.assertLessEqual(aggregate["ci"]["recall@1"]["low"], aggregate["ci"]["recall@1"]["high"])

        for case in cases:
            self.assertIsNone(case["latency_ms"])
            self.assertIsNone(case["tokens"])
            self.assertIsNone(case["cost_usd"])
        for field in ("latency_ms", "tokens", "cost_usd"):
            self.assertEqual(
                aggregate["usage"][field],
                {"total": None, "mean": None, "observed": 0, "missing": 4},
            )

    def test_repeating_a_deterministic_run_yields_the_same_report_bytes(self):
        first = runner.run_benchmark(self.dataset, [("local", runner.get_system("local"))])
        second = runner.run_benchmark(self.dataset, [("local", runner.get_system("local"))])
        self.assertEqual(first, second)
        self.assertEqual(runner.render_report(first), runner.render_report(second))
        self.assertTrue(runner.render_report(first).endswith("\n"))

    def test_run_reports_denominator_weights_for_every_metric(self):
        report = runner.run_benchmark(self.dataset, [("local", runner.get_system("local"))])
        self.assertEqual(
            report["systems"][0]["aggregate"]["denominators"],
            {
                "recall@1": 3,
                "recall@2": 3,
                "recall@3": 3,
                "mrr": 3,
                "ndcg@1": 3,
                "ndcg@2": 3,
                "ndcg@3": 3,
                "exact_match": 3,
                "citation_precision": 0,
                "citation_recall": 3,
                "citation_f1": 3,
            },
        )

    def test_local_run_does_not_touch_the_socket_module(self):
        from unittest import mock

        with mock.patch("socket.socket", side_effect=AssertionError("network call")), mock.patch(
            "socket.create_connection", side_effect=AssertionError("network call")
        ):
            report = runner.run_benchmark(self.dataset, [("local", runner.get_system("local"))])
        self.assertEqual(report["systems"][0]["aggregate"]["total_cases"], 4)


class MappingAdapter:
    """Tiny test adapter: case_id -> output mapping (raise stored exceptions)."""

    def __init__(self, outputs, profile=None):
        self.outputs = outputs
        self._profile = profile or {"name": "fake", "model_version": "fake-v1", "network": False}

    def profile(self):
        return self._profile

    def run(self, case):
        value = self.outputs.get(case["case_id"], {})
        if isinstance(value, BaseException):
            raise value
        return value


class FailureUsageAndValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        path = self.tmp / "dataset.jsonl"
        path.write_text(jsonl([META, *CASES]), encoding="utf-8")
        self.dataset = runner.load_dataset(path)

    def test_failed_case_counts_zero_in_denominators_and_partial_usage_is_null(self):
        outputs = {
            "case-a": {
                "ranked_ids": ["doc-a"],
                "answer": "agent memory",
                "citations": ["doc-a"],
                "latency_ms": 10.0,
                "tokens": 100,
                "cost_usd": 0.001,
            },
            "case-b": RuntimeError("boom"),
            "case-c": {"ranked_ids": ["doc-c"]},
            "case-d": {"ranked_ids": ["doc-a"]},
        }
        report = runner.run_benchmark(self.dataset, [("fake", MappingAdapter(outputs))])
        system = report["systems"][0]
        failed = system["cases"][1]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"], "RuntimeError: boom")
        self.assertIsNone(failed["output"])
        self.assertEqual(failed["metrics"]["recall@1"], 0.0)
        self.assertEqual(failed["metrics"]["citation_recall"], 0.0)
        self.assertIsNone(failed["metrics"]["citation_precision"])
        self.assertIsNone(failed["latency_ms"])
        self.assertIsNone(failed["tokens"])
        self.assertIsNone(failed["cost_usd"])
        aggregate = system["aggregate"]
        self.assertEqual(aggregate["ok_cases"], 3)
        self.assertEqual(aggregate["failed_cases"], 1)
        # The failed case is one of the three gold-bearing cases, not skipped.
        self.assertAlmostEqual(aggregate["metrics"]["recall@1"], 1 / 3)
        self.assertAlmostEqual(aggregate["metrics"]["exact_match"], 1 / 3)
        self.assertAlmostEqual(aggregate["metrics"]["citation_recall"], 1 / 3)
        self.assertEqual(aggregate["metrics"]["citation_precision"], 1.0)
        self.assertAlmostEqual(aggregate["metrics"]["citation_f1"], 0.5)
        self.assertEqual(
            aggregate["usage"]["latency_ms"],
            {"total": None, "mean": None, "observed": 1, "missing": 3},
        )
        self.assertEqual(
            aggregate["usage"]["tokens"],
            {"total": None, "mean": None, "observed": 1, "missing": 3},
        )
        self.assertEqual(
            aggregate["usage"]["cost_usd"],
            {"total": None, "mean": None, "observed": 1, "missing": 3},
        )

    def test_complete_usage_is_summed_and_a_measured_zero_is_not_null(self):
        outputs = {}
        for index, case in enumerate(CASES):
            outputs[case["case_id"]] = {
                "ranked_ids": [],
                "latency_ms": float(index + 1),
                "tokens": index * 10,
                "cost_usd": (index + 1) / 100,
            }
        report = runner.run_benchmark(self.dataset, [("fake", MappingAdapter(outputs))])
        usage = report["systems"][0]["aggregate"]["usage"]
        self.assertEqual(usage["latency_ms"], {"total": 10.0, "mean": 2.5, "observed": 4, "missing": 0})
        self.assertEqual(usage["tokens"], {"total": 60, "mean": 15.0, "observed": 4, "missing": 0})
        self.assertAlmostEqual(usage["cost_usd"]["total"], 0.1)
        self.assertAlmostEqual(usage["cost_usd"]["mean"], 0.025)

    def test_missing_fields_are_zero_scored_but_malformed_output_marks_the_case_failed(self):
        outputs = {
            "case-a": {},
            "case-b": {"ranked_ids": "doc-a"},
            "case-c": {"ranked_ids": ["doc-c", "doc-c"]},
            "case-d": {"latency_ms": -1},
        }
        report = runner.run_benchmark(self.dataset, [("fake", MappingAdapter(outputs))])
        cases = report["systems"][0]["cases"]
        self.assertEqual(cases[0]["status"], "ok")
        self.assertEqual(
            cases[0]["output"],
            {"ranked_ids": [], "answer": None, "citations": []},
        )
        self.assertEqual(cases[0]["metrics"]["recall@1"], 0.0)
        self.assertIsNone(cases[0]["metrics"]["citation_precision"])
        for index in (1, 2, 3):
            self.assertEqual(cases[index]["status"], "failed")
            self.assertTrue(cases[index]["error"].startswith("invalid_output:"), cases[index]["error"])
            self.assertIsNone(cases[index]["output"])
        self.assertEqual(cases[1]["metrics"]["recall@1"], 0.0)
        self.assertIsNone(cases[2]["metrics"]["recall@1"])
        self.assertEqual(cases[3]["metrics"]["recall@1"], 0.0)

    def test_invalid_profiles_and_unknown_system_names_are_rejected(self):
        from arle.errors import ArleError

        class BadProfile:
            def profile(self):
                return {"name": "missing-model-version"}

            def run(self, case):
                return {}

        with self.assertRaises(ArleError) as caught:
            runner.run_benchmark(self.dataset, [("bad", BadProfile())])
        self.assertEqual(caught.exception.code, "invalid_system_profile")
        with self.assertRaises(ArleError) as caught:
            runner.get_system("does-not-exist")
        self.assertEqual(caught.exception.code, "unknown_system")
        self.assertIn("local", caught.exception.message)


class PairedComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        path = self.tmp / "dataset.jsonl"
        path.write_text(jsonl([META, *CASES]), encoding="utf-8")
        self.dataset = runner.load_dataset(path)
        self.baseline = MappingAdapter({
            "case-a": {"ranked_ids": ["doc-a"]},
            "case-b": {"ranked_ids": ["doc-b"]},
            "case-c": {"ranked_ids": ["doc-c"]},
            "case-d": {"ranked_ids": ["doc-a"]},
        }, profile={"name": "baseline", "model_version": "baseline-v1"})
        self.candidate = MappingAdapter({
            "case-a": {"ranked_ids": ["doc-a"]},
            "case-b": {"ranked_ids": ["doc-b", "doc-a"]},
            "case-c": {"ranked_ids": ["doc-c"]},
            "case-d": {"ranked_ids": ["doc-a"]},
        }, profile={"name": "candidate", "model_version": "candidate-v1"})

    def test_comparison_reports_seeded_paired_delta_ci_and_na(self):
        report = runner.run_benchmark(
            self.dataset, [("baseline", self.baseline), ("candidate", self.candidate)]
        )
        self.assertEqual([system["name"] for system in report["systems"]], ["baseline", "candidate"])
        self.assertEqual([system["model_version"] for system in report["systems"]], ["baseline-v1", "candidate-v1"])
        self.assertEqual(len(report["comparisons"]), 1)
        comparison = report["comparisons"][0]
        self.assertEqual(comparison["baseline"], "baseline")
        self.assertEqual(comparison["system"], "candidate")
        # Candidate moves doc-a to rank 2 for case-b: no gain at k=1, gain at k>=2.
        self.assertEqual(comparison["delta"]["recall@1"], 0.0)
        self.assertAlmostEqual(comparison["delta"]["recall@2"], 1 / 3)
        self.assertAlmostEqual(comparison["delta"]["recall@3"], 1 / 3)
        self.assertEqual(comparison["delta"]["exact_match"], 0.0)
        self.assertIsNone(comparison["delta"]["citation_precision"])
        self.assertEqual(comparison["na"]["citation_precision"], "zero_denominator")
        ci = comparison["ci"]["recall@2"]
        self.assertIsInstance(ci, dict)
        self.assertGreaterEqual(ci["low"], 0.0)
        self.assertLessEqual(ci["high"], 1.0)
        self.assertIsNone(comparison["ci"]["citation_precision"])
        again = runner.run_benchmark(
            self.dataset, [("baseline", self.baseline), ("candidate", self.candidate)]
        )
        self.assertEqual(report, again)

    def test_swapping_system_roles_flips_the_paired_delta_and_mirrors_its_ci(self):
        forward = runner.run_benchmark(
            self.dataset, [("baseline", self.baseline), ("candidate", self.candidate)]
        )["comparisons"][0]
        backward = runner.run_benchmark(
            self.dataset, [("candidate", self.candidate), ("baseline", self.baseline)]
        )["comparisons"][0]
        self.assertAlmostEqual(backward["delta"]["recall@2"], -forward["delta"]["recall@2"])
        self.assertAlmostEqual(backward["ci"]["recall@2"]["low"], -forward["ci"]["recall@2"]["high"])
        self.assertAlmostEqual(backward["ci"]["recall@2"]["high"], -forward["ci"]["recall@2"]["low"])

    def test_single_system_runs_have_no_comparison(self):
        report = runner.run_benchmark(self.dataset, [("baseline", self.baseline)])
        self.assertEqual(report["comparisons"], [])


class EvalCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dataset = self.tmp / "dataset.jsonl"
        self.dataset.write_text(jsonl([META, *CASES]), encoding="utf-8")

    def run_arle(self, *args, env=None):
        env_vars = os.environ.copy()
        existing_pythonpath = env_vars.get("PYTHONPATH")
        env_vars["PYTHONPATH"] = str(SRC) + (
            os.pathsep + existing_pythonpath if existing_pythonpath else ""
        )
        env_vars.pop("ARLE_DB", None)
        if env:
            env_vars.update(env)
        return subprocess.run(
            [sys.executable, "-m", "arle", *(str(arg) for arg in args)],
            cwd=str(self.tmp),
            env=env_vars,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def invoke_error(self, *args):
        proc = self.run_arle(*args)
        self.assertNotEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertIsNone(payload["data"])
        self.assertTrue(payload["errors"])
        return payload

    def test_cli_eval_writes_report_outside_repo_and_ignores_no_telemetry(self):
        out = self.tmp / "report.json"
        proc = self.run_arle("eval", "--dataset", self.dataset, "--system", "local", "--out", out)
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["data"]["out"], str(out.resolve()))
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(payload["data"]["report"], report)
        self.assertEqual(out.read_text(encoding="utf-8"), runner.render_report(report))
        system = report["systems"][0]
        self.assertEqual(system["name"], "local")
        self.assertEqual(system["model_version"], "local-lexical-v1")
        self.assertEqual(system["aggregate"]["total_cases"], 4)
        self.assertAlmostEqual(system["aggregate"]["metrics"]["recall@1"], 1 / 3)
        self.assertEqual(report["meta"]["corpus_hash"], META["corpus_hash"])
        self.assertEqual(report["meta"]["seed"], 1729)
        self.assertEqual(report["meta"]["k_values"], [1, 2, 3])
        self.assertEqual(report["meta"]["bootstrap"], {"samples": 200, "confidence": 0.9, "seed": 7})
        self.assertEqual(report["meta"]["budget"], META["budget"])
        self.assertIsNone(system["cases"][0]["latency_ms"])
        self.assertIsNone(system["aggregate"]["usage"]["latency_ms"]["total"])

        out2 = self.tmp / "report-2.json"
        again = self.run_arle("eval", "--dataset", self.dataset, "--system", "local", "--out", out2)
        self.assertEqual(again.returncode, 0, msg=again.stdout + again.stderr)
        self.assertEqual(out.read_bytes(), out2.read_bytes())

    def test_report_inside_a_git_worktree_is_refused_before_writing(self):
        target = ROOT / "reports" / ("t23-should-not-exist-" + uuid.uuid4().hex + ".json")
        self.assertFalse(target.exists())
        payload = self.invoke_error(
            "eval", "--dataset", self.dataset, "--system", "local", "--out", target
        )
        self.assertEqual(payload["errors"][0]["code"], "report_in_git_repo")
        self.assertFalse(target.exists())

    def test_cli_eval_argument_and_dataset_errors_use_the_common_envelope(self):
        out = self.tmp / "report.json"
        payload = self.invoke_error("eval", "--dataset", self.dataset, "--system", "local")
        self.assertEqual(payload["errors"][0]["code"], "usage_error")
        payload = self.invoke_error(
            "eval", "--dataset", self.dataset, "--system", "does-not-exist", "--out", out
        )
        self.assertEqual(payload["errors"][0]["code"], "unknown_system")
        payload = self.invoke_error(
            "eval", "--dataset", self.tmp / "missing.jsonl", "--system", "local", "--out", out
        )
        self.assertEqual(payload["errors"][0]["code"], "dataset_unreadable")
        broken = self.tmp / "broken.jsonl"
        broken.write_text("{not json\n", encoding="utf-8")
        payload = self.invoke_error(
            "eval", "--dataset", broken, "--system", "local", "--out", out
        )
        self.assertEqual(payload["errors"][0]["code"], "invalid_dataset")
        self.assertFalse(out.exists())
        payload = self.invoke_error(
            "eval", "--dataset", self.dataset, "--system", "local",
            "--baseline", "local", "--out", out,
        )
        self.assertEqual(payload["errors"][0]["code"], "invalid_option")

class CandidateOrderBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        path = self.tmp / "dataset.jsonl"
        path.write_text(jsonl([META, *CASES]), encoding="utf-8")
        self.dataset = runner.load_dataset(path)

    def test_candidate_order_baseline_keeps_fixture_order(self):
        adapter = runner.get_system("candidate-order")
        profile = adapter.profile()
        self.assertEqual(profile["model_version"], "candidate-order-v1")
        self.assertIs(profile["network"], False)
        self.assertEqual(
            [adapter.run(case)["ranked_ids"] for case in self.dataset.cases],
            [
                ["doc-a", "doc-b", "doc-c"],
                ["doc-b", "doc-c", "doc-a"],
                ["doc-c"],
                ["doc-a"],
            ],
        )

    def test_cli_baseline_option_adds_a_seeded_paired_comparison(self):
        out = self.tmp / "comparison-report.json"
        proc = subprocess.run(
            [
                sys.executable, "-m", "arle", "eval",
                "--dataset", str(self.tmp / "dataset.jsonl"),
                "--system", "local",
                "--baseline", "candidate-order",
                "--out", str(out),
            ],
            cwd=str(self.tmp),
            env={**os.environ, "PYTHONPATH": str(SRC)},
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(
            [system["name"] for system in report["systems"]],
            ["candidate-order", "local"],
        )
        comparison = report["comparisons"][0]
        self.assertEqual(comparison["baseline"], "candidate-order")
        self.assertEqual(comparison["system"], "local")
        self.assertEqual(comparison["delta"]["recall@1"], 0.0)
        self.assertAlmostEqual(comparison["delta"]["recall@2"], 1 / 3)
        self.assertIsInstance(comparison["ci"]["recall@2"], dict)
        self.assertLessEqual(
            comparison["ci"]["recall@2"]["low"], comparison["ci"]["recall@2"]["high"]
        )

class ReportWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_write_report_creates_missing_parents_and_wraps_os_errors(self):
        from arle.errors import ArleError

        target = self.tmp / "nested" / "deeper" / "report.json"
        runner.write_report(target, {"report_version": "1.0"})
        self.assertEqual(target.read_text(encoding="utf-8"), '{\n  "report_version": "1.0"\n}\n')
        blocker = self.tmp / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        with self.assertRaises(ArleError) as caught:
            runner.write_report(blocker / "report.json", {"report_version": "1.0"})
        self.assertEqual(caught.exception.code, "report_unwritable")


if __name__ == "__main__":
    unittest.main()