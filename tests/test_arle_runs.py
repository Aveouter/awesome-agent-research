"""Offline acceptance tests for T22: resumable, cancellable research jobs.

Every SQLite database, fixture document and scripted provider lives in a
temporary directory. Providers are deterministic fakes; no socket or paid
model is opened. The T18 tests are the fixture/helper source, which keeps the
new job tests on the same synthetic corpus.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from arle import cli as arle_cli  # noqa: E402
from arle.db import open_database, use_database  # noqa: E402
from arle.errors import ArleError  # noqa: E402
from arle.migrations import apply_migrations  # noqa: E402
from arle.research import ResearchLimits  # noqa: E402
from arle.runs import (  # noqa: E402
    cancel_research_job,
    get_research_job,
    resume_research_job,
    start_research_job,
)
from test_arle_research import (  # noqa: E402
    FixtureExtractionProvider,
    FixtureVerifierProvider,
    ResearchTestBase,
    _run_cli,
)

QUESTION = "What accuracy does SyntheticLM report on the MiniBench test split?"
LIMITS = dict(
    max_papers=5,
    max_calls=8,
    max_tokens=65536,
    max_seconds=120.0,
    k=1,
    call_timeout_seconds=30.0,
)
RESEARCH_ARGS = ("--max-papers", "5", "--max-calls", "8", "--k", "1")


def _limits(**overrides):
    values = dict(LIMITS)
    values.update(overrides)
    return ResearchLimits(**values)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _job_state_snapshot(connection):
    """All mutable T18/T22 rows a stale lease must leave untouched."""

    queries = {
        "claims": "SELECT * FROM claims ORDER BY claim_id",
        "evidence": "SELECT * FROM evidence ORDER BY evidence_id",
        "claim_evidence": "SELECT * FROM claim_evidence ORDER BY claim_id, ordinal",
        "evidence_checks": "SELECT * FROM evidence_checks ORDER BY claim_id, evidence_id, check_name",
        "job": "SELECT * FROM research_jobs ORDER BY run_id",
        "runs": "SELECT run_id, stop_reason FROM research_runs ORDER BY run_id",
        "stages": "SELECT * FROM research_job_stages ORDER BY ordinal",
    }
    return {
        name: [tuple(row) for row in connection.execute(sql).fetchall()]
        for name, sql in queries.items()
    }


class InjectedCrash(BaseException):
    """Raised by a failpoint to simulate an abrupt worker crash."""


class RecordingProvider:
    """Record every prompt/response while delegating to a T18 fixture fake."""

    def __init__(self, inner):
        self.inner = inner
        self.name = lower_name(inner)
        self.calls = 0
        self.prompts = []
        self.responses = []

    def generate_json(self, prompt, schema, limits):
        response = self.inner.generate_json(prompt, schema, limits)
        self.calls += 1
        self.prompts.append(prompt)
        self.responses.append(response)
        return response


def lower_name(provider):
    return getattr(provider, "name", type(provider).__name__)


class BlockingVerifier:
    """A verifier that blocks the first provider call until the test releases it."""

    name = "fixture-verifier"

    def __init__(self):
        self.inner = FixtureVerifierProvider()
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def generate_json(self, prompt, schema, limits):
        self.calls += 1
        self.entered.set()
        if not self.release.wait(timeout=20):
            raise TimeoutError("test did not release the blocking verifier")
        return self.inner.generate_json(prompt, schema, limits)


class RunControlTests(ResearchTestBase):
    maxDiff = None

    # --- shared helpers ---------------------------------------------------
    def cli_research(self, provider, verifier, extra=()):
        argv = ["--db", str(self.db), "research", "--question", QUESTION, *extra]
        with mock.patch(
            "arle.commands.research.build_provider", return_value=provider
        ), mock.patch(
            "arle.commands.research.build_verifier_provider", return_value=verifier
        ):
            return _run_cli(argv)

    def cli_research_ok(self, provider, verifier, extra=()):
        code, payload, raw = self.cli_research(provider, verifier, extra)
        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [])
        return payload["data"]

    def interrupt_after_first_extract(self):
        fixture = self.seed_main_fixture()
        provider = RecordingProvider(FixtureExtractionProvider(fixture["specs"]))
        verifier = FixtureVerifierProvider()
        seen = []

        def failpoint(stage):
            seen.append(dict(stage))
            if stage["stage"] == "extract" and stage["ordinal"] == 1:
                raise InjectedCrash("synthetic interrupt after extract")

        with use_database(str(self.db)) as connection:
            with self.assertRaises(InjectedCrash):
                start_research_job(
                    connection,
                    QUESTION,
                    limits=_limits(),
                    extraction_provider=provider,
                    verification_provider=verifier,
                    failpoint=failpoint,
                )
            detail = get_research_job(
                connection,
                connection.execute(
                    "SELECT run_id FROM research_jobs"
                ).fetchone()[0],
            )
        return fixture, provider, verifier, detail, seen

    # --- CLI + migration contract ----------------------------------------
    def test_run_control_commands_and_research_idempotency_flag_are_registered(self):
        parser = arle_cli.build_parser()
        subparsers = [
            action
            for action in parser._actions
            if isinstance(action, argparse._SubParsersAction)
        ]
        self.assertEqual(len(subparsers), 1)
        for name in ("research", "get-run", "get-research-run", "resume", "cancel"):
            self.assertIn(name, subparsers[0].choices)
        args = parser.parse_args(
            [
                "--db",
                str(self.db),
                "research",
                "--question",
                "Which fixture question?",
                "--idempotency-key",
                "key-1",
            ]
        )
        self.assertEqual(args.idempotency_key, "key-1")
        for name in ("resume", "cancel", "get-run"):
            parsed = parser.parse_args(
                ["--db", str(self.db), name, "--run-id", "run-1"]
            )
            self.assertEqual(parsed.run_id, "run-1")

    def test_unknown_and_blank_run_ids_use_stable_envelope_errors(self):
        for name in ("get-run", "resume", "cancel"):
            with self.subTest(command=name):
                payload = self.run_error(name, "--run-id", "missing-run")
                self.assertEqual(payload["errors"][0]["code"], "research_run_not_found")
                payload = self.run_error(name, "--run-id", "   ")
                self.assertEqual(payload["errors"][0]["code"], "invalid_run_id")

    def test_migration_0023_adds_job_stage_tables_and_cancelled_stop_reason(self):
        self.run_error("get-run", "--run-id", "missing-run")  # opens + migrates DB
        connection = sqlite3.connect(str(self.db))
        try:
            versions = [
                row[0]
                for row in connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
            self.assertEqual(
                versions,
                ["0001", "0010", "0011", "0020", "0021", "0022", "0023"],
            )
            ledger = dict(
                connection.execute(
                    "SELECT version, name FROM schema_migrations"
                ).fetchall()
            )
            self.assertEqual(ledger["0023"], "0023_runs")
            names = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'index')"
                )
            }
            self.assertTrue({"research_jobs", "research_job_stages"} <= names)
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(research_jobs)")
            }
            self.assertTrue(
                {
                    "run_id",
                    "request_sha256",
                    "idempotency_key",
                    "state",
                    "lease_owner",
                    "lease_token",
                    "lease_expires_at",
                    "cancel_requested",
                }
                <= columns
            )
            stage_columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(research_job_stages)"
                )
            }
            self.assertTrue(
                {
                    "run_id",
                    "ordinal",
                    "stage",
                    "state",
                    "input_sha256",
                    "output_sha256",
                    "budget_json",
                }
                <= stage_columns
            )
            connection.execute(
                "INSERT INTO research_runs (run_id, schema_version, question, "
                "stop_reason, corpus_snapshot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("cancelled-probe", "1.0", "Probe?", "cancelled", "{}", "t"),
            )
            connection.commit()
        finally:
            connection.close()

    def test_migration_0023_preserves_existing_t18_runs_and_artifacts(self):
        old_dir = self.tmp / "migrations-0022"
        old_dir.mkdir()
        for source in (ROOT / "src" / "arle" / "migrations").glob("*.py"):
            if source.name[:4] < "0023":
                shutil.copyfile(source, old_dir / source.name)
        connection = sqlite3.connect(str(self.db))
        try:
            applied = apply_migrations(connection, old_dir)
            self.assertEqual(applied, ["0001", "0010", "0011", "0020", "0021", "0022"])
            connection.execute(
                "INSERT INTO research_runs (run_id, schema_version, question, "
                "stop_reason, corpus_snapshot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("t18-run", "1.0", "Old question?", "completed", "{}", "2026-01-01T00:00:00Z"),
            )
            connection.execute(
                "INSERT INTO research_artifacts (artifact_id, run_id, ordinal, kind, "
                "content, content_sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("t18-artifact", "t18-run", 1, "evidence_package", "{}", "a" * 64, "t"),
            )
            connection.commit()
        finally:
            connection.close()

        upgraded = open_database(str(self.db))
        try:
            versions = [
                row[0]
                for row in upgraded.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
            self.assertEqual(versions[-1], "0023")
            preserved = upgraded.execute(
                "SELECT run_id, question, stop_reason FROM research_runs"
            ).fetchall()
            self.assertEqual(
                [tuple(row) for row in preserved],
                [("t18-run", "Old question?", "completed")],
            )
            self.assertEqual(
                upgraded.execute(
                    "SELECT artifact_id, run_id FROM research_artifacts"
                ).fetchall()[0][0],
                "t18-artifact",
            )
            self.assertEqual(upgraded.execute("PRAGMA foreign_key_check").fetchall(), [])
            upgraded.execute("DELETE FROM research_runs WHERE run_id = 't18-run'")
            self.assertEqual(
                upgraded.execute("SELECT COUNT(*) FROM research_artifacts").fetchone()[0],
                0,
            )
            upgraded.commit()
        finally:
            upgraded.close()

    # --- idempotency ------------------------------------------------------
    def test_same_key_same_input_reuses_the_run_and_makes_no_new_calls(self):
        fixture = self.seed_main_fixture()
        provider = RecordingProvider(FixtureExtractionProvider(fixture["specs"]))
        verifier = FixtureVerifierProvider()
        extra = ("--idempotency-key", "job-key-1", *RESEARCH_ARGS)
        first = self.cli_research_ok(provider, verifier, extra)
        calls_after_first = provider.calls
        verifier_calls = verifier.calls

        second = self.cli_research_ok(provider, verifier, extra)

        self.assertEqual(second, first)
        self.assertEqual(provider.calls, calls_after_first)
        self.assertEqual(verifier.calls, verifier_calls)
        detail = self.run_ok("get-run", "--run-id", first["run_id"])["data"]
        self.assertEqual(detail["state"], "completed")
        self.assertEqual(detail["stop_reason"], "completed")
        self.assertEqual(detail["idempotency_key"], "job-key-1")
        self.assertEqual(detail["package"], first)
        self.assertEqual(detail["run"]["run_id"], first["run_id"])
        self.assertGreaterEqual(detail["attempts"], 1)
        connection = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_jobs").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0], 1
            )
        finally:
            connection.close()

    def test_same_key_different_input_conflicts_before_any_new_work(self):
        fixture = self.seed_main_fixture()
        provider = RecordingProvider(FixtureExtractionProvider(fixture["specs"]))
        verifier = FixtureVerifierProvider()
        extra = ("--idempotency-key", "job-key-conflict", *RESEARCH_ARGS)
        first = self.cli_research_ok(provider, verifier, extra)
        calls = provider.calls

        payload = self.run_error(
            "research",
            "--question",
            "What is a completely different question?",
            "--idempotency-key",
            "job-key-conflict",
            *RESEARCH_ARGS,
        )
        self.assertEqual(payload["errors"][0]["code"], "idempotency_conflict")

        payload = self.run_error(
            "research",
            "--question",
            QUESTION,
            "--idempotency-key",
            "job-key-conflict",
            "--max-papers",
            "5",
            "--max-calls",
            "7",
            "--k",
            "1",
        )
        self.assertEqual(payload["errors"][0]["code"], "idempotency_conflict")
        self.assertEqual(provider.calls, calls)
        connection = sqlite3.connect(str(self.db))
        try:
            rows = connection.execute(
                "SELECT run_id FROM research_jobs WHERE idempotency_key = ?",
                ("job-key-conflict",),
            ).fetchall()
            self.assertEqual([row[0] for row in rows], [first["run_id"]])
        finally:
            connection.close()

    # --- interruption / resume -------------------------------------------
    def test_interrupted_after_extract_resumes_without_repeating_completed_extract_call(self):
        fixture, provider, verifier, detail, seen = self.interrupt_after_first_extract()
        run_id = detail["run_id"]
        self.assertEqual(detail["state"], "interrupted")
        self.assertEqual(detail["stop_reason"], "interrupted")
        self.assertIsNone(detail["package"])
        self.assertIsNone(detail["run"])
        self.assertEqual(provider.calls, 1)
        self.assertEqual(len(detail["stages"]), 1)
        stage = detail["stages"][0]
        self.assertEqual(stage["ordinal"], 1)
        self.assertEqual(stage["stage"], "extract")
        self.assertEqual(stage["state"], "completed")
        self.assertEqual(stage["input_sha256"], _sha(provider.prompts[0]))
        self.assertEqual(stage["output_sha256"], _sha(provider.responses[0]))
        self.assertEqual(len(stage["input_sha256"]), 64)
        self.assertEqual(len(stage["output_sha256"]), 64)
        self.assertEqual(stage["budget"]["calls"], 1)
        self.assertEqual(
            stage["budget"]["estimated_tokens"],
            stage["budget"]["prompt_tokens"] + stage["budget"]["response_tokens"],
        )
        self.assertGreater(stage["budget"]["prompt_tokens"], 0)
        self.assertGreater(stage["budget"]["response_tokens"], 0)
        self.assertGreaterEqual(stage["budget"]["elapsed_ms"], 0)
        self.assertIn("max_tokens", stage["budget"])
        self.assertIn("timeout_seconds", stage["budget"])
        self.assertEqual(seen[0]["run_id"], run_id)
        self.assertTrue(detail["error"])

        before_resume = provider.calls
        with use_database(str(self.db)) as connection:
            outcome = resume_research_job(
                connection,
                run_id,
                extraction_provider=provider,
                verification_provider=verifier,
            )
            after = get_research_job(connection, run_id)
        self.assertEqual(provider.calls, 2)
        self.assertEqual(provider.calls - before_resume, 1)
        self.assertEqual(verifier.calls, 2)
        self.assertEqual(outcome.package["execution"]["stop_reason"], "completed")
        self.assertEqual(outcome.package["execution"]["usage"]["calls"], 4)
        self.assertEqual(after["state"], "completed")
        self.assertEqual(after["stop_reason"], "completed")
        self.assertEqual(after["package"], outcome.package)
        stages = after["stages"]
        self.assertEqual([item["ordinal"] for item in stages], [1, 2, 3, 4])
        self.assertEqual(
            [item["stage"] for item in stages],
            ["extract", "verify", "extract", "verify"],
        )

        before_repeat = provider.calls
        with use_database(str(self.db)) as connection:
            repeated = resume_research_job(
                connection, run_id, extraction_provider=provider, verification_provider=verifier
            )
        self.assertEqual(provider.calls, before_repeat)
        self.assertEqual(repeated.package, outcome.package)

        loaded = self.run_ok("get-research-run", "--run-id", run_id)["data"]
        self.assertEqual(loaded["package"], outcome.package)

    def test_cli_resume_continues_an_interrupted_job_from_its_recorded_checkpoints(self):
        _fixture, provider, verifier, detail, _seen = self.interrupt_after_first_extract()
        self.assertEqual(provider.calls, 1)
        with mock.patch("arle.runs.build_provider", return_value=provider), mock.patch(
            "arle.runs.build_verifier_provider", return_value=verifier
        ):
            code, payload, raw = _run_cli(
                ["--db", str(self.db), "resume", "--run-id", detail["run_id"]]
            )
        self.assertEqual(code, 0, msg=raw.decode("utf-8"))
        self.assertEqual(payload["errors"], [])
        package = payload["data"]
        self.assertEqual(package["execution"]["stop_reason"], "completed")
        self.assertEqual(provider.calls, 2)
        self.assertEqual(verifier.calls, 2)
        after = self.run_ok("get-run", "--run-id", detail["run_id"])["data"]
        self.assertEqual(after["state"], "completed")
        self.assertEqual(after["package"], package)

    def test_cancel_after_extract_returns_partial_package_without_new_calls(self):
        fixture, provider, verifier, detail, _seen = self.interrupt_after_first_extract()
        run_id = detail["run_id"]
        calls = provider.calls
        data = self.run_ok("cancel", "--run-id", run_id)["data"]
        self.assertEqual(provider.calls, calls)
        self.assertEqual(data["state"], "cancelled")
        self.assertEqual(data["stop_reason"], "cancelled")
        package = data["package"]
        self.assertEqual(package["execution"]["stop_reason"], "cancelled")
        self.assertTrue(package["execution"]["pending_claims"])
        self.assertEqual(package["claims"], [])
        self.assertEqual(package["comparisons"], None)
        self.assertEqual(package["citations"], [])
        self.assertIn(
            "cancelled", [item["code"] for item in package["open_questions"]]
        )

        after = self.run_ok("get-run", "--run-id", run_id)["data"]
        self.assertEqual(after["state"], "cancelled")
        self.assertEqual(after["package"], package)
        loaded = self.run_ok("get-research-run", "--run-id", run_id)["data"]
        self.assertEqual(loaded["package"]["execution"]["stop_reason"], "cancelled")

        again = self.run_ok("cancel", "--run-id", run_id)["data"]
        self.assertEqual(again["state"], "cancelled")
        with use_database(str(self.db)) as connection:
            resumed = resume_research_job(
                connection, run_id, extraction_provider=provider, verification_provider=verifier
            )
        self.assertEqual(provider.calls, calls)
        self.assertEqual(resumed.package["execution"]["stop_reason"], "cancelled")

    def test_cancel_requested_mid_run_stops_before_the_next_provider_stage(self):
        fixture = self.seed_main_fixture()
        provider = RecordingProvider(FixtureExtractionProvider(fixture["specs"]))
        verifier = FixtureVerifierProvider()
        cancel_seen = {}

        def failpoint(stage):
            if stage["stage"] == "extract" and stage["ordinal"] == 1:
                with use_database(str(self.db)) as other:
                    outcome = cancel_research_job(other, stage["run_id"])
                    cancel_seen["state"] = outcome.job["state"]
                    cancel_seen["requested"] = outcome.job["cancel_requested"]

        with use_database(str(self.db)) as connection:
            outcome = start_research_job(
                connection,
                QUESTION,
                limits=_limits(),
                extraction_provider=provider,
                verification_provider=verifier,
                failpoint=failpoint,
            )
            detail = get_research_job(connection, outcome.job["run_id"])
        self.assertEqual(cancel_seen["state"], "running")
        self.assertTrue(cancel_seen["requested"])
        self.assertEqual(provider.calls, 1)
        self.assertEqual(verifier.calls, 0)
        self.assertEqual(outcome.package["execution"]["stop_reason"], "cancelled")
        self.assertEqual(detail["state"], "cancelled")
        self.assertEqual(detail["stop_reason"], "cancelled")
        self.assertTrue(detail["cancel_requested"])
        self.assertTrue(detail["package"]["execution"]["pending_claims"])
        self.assertIn(
            "cancelled",
            [item["code"] for item in detail["package"]["open_questions"]],
        )

    # --- lease ------------------------------------------------------------
    def test_two_workers_racing_resume_are_serialised_by_the_lease(self):
        fixture, provider, verifier, detail, _seen = self.interrupt_after_first_extract()
        run_id = detail["run_id"]
        blocking = BlockingVerifier()
        result = {}

        def worker_a():
            connection = open_database(str(self.db))
            try:
                result["a"] = resume_research_job(
                    connection,
                    run_id,
                    extraction_provider=provider,
                    verification_provider=blocking,
                    lease_owner="worker-a",
                )
            except BaseException as exc:  # pragma: no cover - asserted below
                result["a_error"] = exc
            finally:
                connection.close()

        thread = threading.Thread(target=worker_a, name="worker-a")
        thread.start()
        try:
            self.assertTrue(blocking.entered.wait(15), "worker-a did not reach verify")
            competitor_provider = FixtureExtractionProvider(fixture["specs"])
            competitor_verifier = FixtureVerifierProvider()
            connection_b = open_database(str(self.db))
            try:
                with self.assertRaises(ArleError) as raised:
                    resume_research_job(
                        connection_b,
                        run_id,
                        extraction_provider=competitor_provider,
                        verification_provider=competitor_verifier,
                        lease_owner="worker-b",
                    )
                self.assertEqual(raised.exception.code, "run_lease_held")
                self.assertEqual(competitor_provider.calls, 0)
                self.assertEqual(competitor_verifier.calls, 0)
                held = get_research_job(connection_b, run_id)
                self.assertEqual(held["state"], "running")
                self.assertEqual(held["lease"]["owner"], "worker-a")
            finally:
                connection_b.close()
        finally:
            blocking.release.set()
            thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertNotIn("a_error", result)
        self.assertEqual(result["a"].package["execution"]["stop_reason"], "completed")
        with use_database(str(self.db)) as connection:
            final = get_research_job(connection, run_id)
        self.assertEqual(final["state"], "completed")
        self.assertEqual([item["ordinal"] for item in final["stages"]], [1, 2, 3, 4])
        self.assertEqual(len({item["ordinal"] for item in final["stages"]}), 4)
        connection = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_job_stages").fetchone()[0],
                4,
            )
        finally:
            connection.close()

    def test_expired_lease_takeover_is_fenced_against_a_stale_worker(self):
        fixture, provider, verifier, detail, _seen = self.interrupt_after_first_extract()
        run_id = detail["run_id"]
        lease_now = [0.0]
        blocking = BlockingVerifier()
        result = {}

        def lease_clock():
            return lease_now[0]

        state_snapshot = _job_state_snapshot


        def worker_a():
            connection = open_database(str(self.db))
            try:
                result["a"] = resume_research_job(
                    connection,
                    run_id,
                    extraction_provider=provider,
                    verification_provider=blocking,
                    lease_owner="worker-a",
                    lease_seconds=10.0,
                    lease_clock=lease_clock,
                )
            except BaseException as exc:
                result["a_error"] = exc
            finally:
                connection.close()

        thread = threading.Thread(target=worker_a, name="stale-lease-worker")
        thread.start()
        connection_b = open_database(str(self.db))
        try:
            self.assertTrue(blocking.entered.wait(15), "worker-a did not reach verify")
            lease_now[0] = 11.0  # expiry is 10.0, so worker-b may take over
            outcome_b = resume_research_job(
                connection_b,
                run_id,
                extraction_provider=FixtureExtractionProvider(fixture["specs"]),
                verification_provider=FixtureVerifierProvider(),
                lease_owner="worker-b",
                lease_seconds=10.0,
                lease_clock=lease_clock,
            )
            self.assertEqual(
                outcome_b.package["execution"]["stop_reason"], "completed"
            )
            held_by_b = get_research_job(connection_b, run_id)
            self.assertEqual(held_by_b["state"], "completed")
            self.assertEqual(held_by_b["lease"], None)
            before_release = state_snapshot(connection_b)
            self.assertEqual(
                connection_b.execute(
                    "SELECT COUNT(*) FROM claims WHERE assessment = 'unverified'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection_b.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 2
            )
        finally:
            blocking.release.set()
            thread.join(30)
            connection_b.close()
        self.assertFalse(thread.is_alive())

        self.assertNotIn("a", result)
        self.assertIn("a_error", result)
        self.assertIsInstance(result["a_error"], ArleError)
        self.assertEqual(result["a_error"].code, "run_lease_lost")

        connection = sqlite3.connect(str(self.db))
        try:
            after_release = state_snapshot(connection)
            self.assertEqual(after_release, before_release)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0], 1
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 2
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM claims WHERE assessment = 'unverified'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_job_stages").fetchone()[0],
                4,
            )
            final = get_research_job(connection, run_id)
            self.assertEqual(final["state"], "completed")
            self.assertEqual(final["stop_reason"], "completed")
            self.assertIsNone(final["lease"])
            self.assertEqual(final["package"], outcome_b.package)
        finally:
            connection.close()

    def test_expired_lease_fences_verify_claim_persistence_of_a_stale_worker(self):
        fixture, provider, verifier, detail, _seen = self.interrupt_after_first_extract()
        run_id = detail["run_id"]
        lease_now = [0.0]
        paused = threading.Event()
        release = threading.Event()
        result = {}

        def lease_clock():
            return lease_now[0]

        def pause_after_verify_checkpoint(event):
            if event["stage"] == "verify" and event["ordinal"] == 2:
                paused.set()
                if not release.wait(20):
                    raise TimeoutError("test did not release the paused stale worker")

        def worker_a():
            connection = open_database(str(self.db))
            try:
                result["a"] = resume_research_job(
                    connection,
                    run_id,
                    extraction_provider=provider,
                    verification_provider=verifier,
                    lease_owner="worker-a",
                    lease_seconds=10.0,
                    lease_clock=lease_clock,
                    failpoint=pause_after_verify_checkpoint,
                )
            except BaseException as exc:
                result["a_error"] = exc
            finally:
                connection.close()

        thread = threading.Thread(target=worker_a, name="stale-verify-worker")
        thread.start()
        connection_b = open_database(str(self.db))
        try:
            self.assertTrue(
                paused.wait(15), "worker-a did not pause after its verify checkpoint"
            )
            self.assertEqual(get_research_job(connection_b, run_id)["state"], "running")
            lease_now[0] = 11.0
            outcome_b = resume_research_job(
                connection_b,
                run_id,
                extraction_provider=FixtureExtractionProvider(fixture["specs"]),
                verification_provider=FixtureVerifierProvider(),
                lease_owner="worker-b",
                lease_seconds=10.0,
                lease_clock=lease_clock,
            )
            self.assertEqual(
                outcome_b.package["execution"]["stop_reason"], "completed"
            )
            before_release = _job_state_snapshot(connection_b)
            self.assertEqual(
                connection_b.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 2
            )
        finally:
            release.set()
            thread.join(30)
            connection_b.close()
        self.assertFalse(thread.is_alive())

        self.assertNotIn("a", result)
        self.assertIn("a_error", result)
        self.assertIsInstance(result["a_error"], ArleError)
        self.assertEqual(result["a_error"].code, "run_lease_lost")

        connection = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(_job_state_snapshot(connection), before_release)
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM claims WHERE assessment = 'unverified'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM research_job_stages").fetchone()[0],
                4,
            )
            final = get_research_job(connection, run_id)
            self.assertEqual(final["state"], "completed")
            self.assertEqual(final["package"], outcome_b.package)
        finally:
            connection.close()

    # --- T18 compatibility ------------------------------------------------
    def test_direct_t18_run_without_a_job_is_still_visible_through_get_run(self):
        from arle.research import run_research

        fixture = self.seed_main_fixture()
        provider = FixtureExtractionProvider(fixture["specs"])
        verifier = FixtureVerifierProvider()
        with use_database(str(self.db)) as connection:
            outcome = run_research(
                connection,
                QUESTION,
                limits=_limits(),
                extraction_provider=provider,
                verification_provider=verifier,
            )
        run_id = outcome.package["run_id"]
        data = self.run_ok("get-run", "--run-id", run_id)["data"]
        self.assertEqual(data["state"], "completed")
        self.assertEqual(data["stop_reason"], "completed")
        self.assertEqual(data["package"], outcome.package)
        self.assertEqual(data["stages"], [])
        self.assertEqual(data["run"]["run_id"], run_id)
        legacy = self.run_ok("get-research-run", "--run-id", run_id)["data"]
        self.assertEqual(legacy["package"], outcome.package)


if __name__ == "__main__":
    unittest.main()
