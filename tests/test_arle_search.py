"""End-to-end tests for T12 paragraph-level BM25 retrieval and filters.

Every SQLite database, fixture and document in this module is synthetic and
lives in a temporary directory.  No test touches the network, the real
repository notes or private attachments.
"""
from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Frozen contract literal: the Work identity namespace (see docs/arle-contract.md).
WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")


def _temporary_directory() -> Path:
    """Create a unique temp directory outside the repository."""
    path = Path(tempfile.gettempdir()) / ("arle-t12-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def work_id_for(alias: str) -> str:
    return str(uuid.uuid5(WORK_ID_NAMESPACE, alias.casefold()))


class SearchTestBase(unittest.TestCase):
    WORKS = [
        {"title": "Synthetic Alpha", "year": 2024, "aliases": ["arxiv:2401.12001"]},
        {"title": "Synthetic Beta", "year": 2024, "aliases": ["arxiv:2401.12002"]},
        {"title": "Synthetic Gamma", "year": 2024, "aliases": ["arxiv:2401.12003"]},
    ]

    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self.fixture_path = self.tmp / "fixture.json"
        self.fixture_path.write_text(
            json.dumps({"works": self.WORKS}), encoding="utf-8"
        )
        self.invoke_ok("seed-fixture", "--fixture", self.fixture_path)
        self.w1, self.w2, self.w3 = [
            work_id_for(work["aliases"][0]) for work in self.WORKS
        ]

    # --- helpers ---------------------------------------------------------
    def write_document(self, name: str, text: str) -> Path:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def run_arle(self, *args, db=None):
        env = os.environ.copy()
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
        env.pop("ARLE_DB", None)
        command = [sys.executable, "-m", "arle", "--db", os.fspath(db or self.db)]
        command.extend(str(arg) for arg in args)
        return subprocess.run(
            command,
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def invoke_ok(self, *args, db=None):
        proc = self.run_arle(*args, db=db)
        self.assertEqual(
            proc.returncode, 0, msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["warnings"], [])
        return payload

    def invoke_error(self, *args, db=None):
        proc = self.run_arle(*args, db=db)
        self.assertNotEqual(
            proc.returncode, 0, msg="expected failure but got stdout:\n" + proc.stdout
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertIsNone(payload["data"])
        self.assertTrue(payload["errors"])
        for diagnostic in payload["errors"]:
            self.assertEqual(set(diagnostic), {"code", "message"})
        return payload

    def ingest(self, work_id: str, name: str, html: str) -> dict:
        path = self.write_document(name, html)
        return self.invoke_ok(
            "ingest", "--work-id", work_id, "--input", str(path)
        )["data"]

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()


class CoreSearchTests(SearchTestBase):
    def test_search_returns_bm25_ranked_traceable_hits_without_passage_text(self):
        document = (
            "<h1>Introduction</h1>\n"
            "<p>retrieval retrieval retrieval uniqueprivatesecret.</p>\n"
            "<h2>Method</h2>\n"
            "<p>retrieval beta beta beta beta.</p>\n"
        )
        ingested = self.ingest(self.w1, "paper.html", document)
        proc = self.run_arle(
            "search-passages", "--query", "retrieval", "--work-id", self.w1
        )
        self.assertEqual(
            proc.returncode, 0, msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        data = payload["data"]
        self.assertEqual(
            set(data), {"query", "k", "work_id", "section", "total", "results"}
        )
        self.assertEqual(data["query"], "retrieval")
        self.assertEqual(data["k"], 5)
        self.assertEqual(data["work_id"], self.w1)
        self.assertIsNone(data["section"])
        self.assertEqual(data["total"], 2)
        self.assertEqual(len(data["results"]), 2)
        first, second = data["results"]
        self.assertEqual(
            set(first),
            {"work_id", "version_id", "passage_id", "section", "ordinal", "locator", "score"},
        )
        self.assertEqual(first["section"], "Introduction")
        self.assertEqual(first["ordinal"], 1)
        expected = ingested["passages"][0]
        self.assertEqual(first["passage_id"], expected["passage_id"])
        self.assertEqual(first["version_id"], ingested["version"]["version_id"])
        self.assertEqual(first["work_id"], self.w1)
        self.assertEqual(first["locator"], expected["locator"])
        self.assertIsInstance(first["score"], float)
        self.assertGreater(first["score"], 0)
        self.assertGreaterEqual(first["score"], second["score"])
        # Matched passage text is not returned: callers read it with get-passage.
        self.assertNotIn("uniqueprivatesecret", proc.stdout)
        self.assertNotIn("text", first)
        self.assertNotIn("content_sha256", first)

    def test_three_synthetic_papers_rank_higher_bm25_first(self):
        texts = {
            self.w1: "retrieval retrieval retrieval retrieval.",
            self.w2: "retrieval retrieval.",
            self.w3: "retrieval.",
        }
        for index, (work_id, text) in enumerate(texts.items()):
            self.ingest(
                work_id,
                "paper-%d.html" % index,
                "<h1>Study</h1>\n<p>" + text + "</p>\n",
            )
        data = self.invoke_ok("search-passages", "--query", "retrieval")["data"]
        self.assertEqual(data["total"], 3)
        self.assertEqual(
            [hit["work_id"] for hit in data["results"]],
            [self.w1, self.w2, self.w3],
        )
        scores = [hit["score"] for hit in data["results"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(scores[0] > scores[1] > scores[2])

    def test_equal_bm25_scores_use_passage_id_tie_break_and_repeat_deterministically(self):
        html = "<h1>Study</h1>\n<p>tiebreak tiebreak alpha.</p>\n"
        first = self.ingest(self.w1, "tie-a.html", html)
        second = self.ingest(self.w2, "tie-b.html", html)
        proc1 = self.run_arle("search-passages", "--query", "tiebreak")
        proc2 = self.run_arle("search-passages", "--query", "tiebreak")
        self.assertEqual(proc1.stdout, proc2.stdout)
        data = json.loads(proc1.stdout)["data"]
        self.assertEqual(data["total"], 2)
        hits = data["results"]
        self.assertEqual(hits[0]["score"], hits[1]["score"])
        ids = [hit["passage_id"] for hit in hits]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(
            set(ids),
            {
                first["passages"][0]["passage_id"],
                second["passages"][0]["passage_id"],
            },
        )

    def test_work_and_section_filters_narrow_results_and_unknown_filters_are_empty(self):
        first = self.ingest(
            self.w1,
            "filter-a.html",
            "<h1>Introduction</h1>\n<p>retrieval alpha.</p>\n"
            "<h2>Method</h2>\n<p>retrieval beta beta.</p>\n",
        )
        second = self.ingest(
            self.w2, "filter-b.html", "<p>retrieval gamma.</p>\n"
        )
        everything = self.invoke_ok("search-passages", "--query", "retrieval")["data"]
        self.assertEqual(everything["total"], 3)
        by_work = self.invoke_ok(
            "search-passages", "--query", "retrieval", "--work-id", self.w1
        )["data"]
        self.assertEqual(by_work["total"], 2)
        self.assertEqual(
            {hit["passage_id"] for hit in by_work["results"]},
            {passage["passage_id"] for passage in first["passages"]},
        )
        by_section = self.invoke_ok(
            "search-passages", "--query", "retrieval", "--section", "Method"
        )["data"]
        self.assertEqual(by_section["total"], 1)
        self.assertEqual(by_section["section"], "Method")
        self.assertEqual(
            by_section["results"][0]["passage_id"], first["passages"][1]["passage_id"]
        )
        combined = self.invoke_ok(
            "search-passages",
            "--query",
            "retrieval",
            "--work-id",
            self.w1,
            "--section",
            "Method",
        )["data"]
        self.assertEqual(
            [hit["passage_id"] for hit in combined["results"]],
            [first["passages"][1]["passage_id"]],
        )
        other_work = self.invoke_ok(
            "search-passages", "--query", "retrieval", "--work-id", self.w2
        )["data"]
        self.assertEqual(
            [hit["passage_id"] for hit in other_work["results"]],
            [second["passages"][0]["passage_id"]],
        )
        # Section labels are matched exactly (case-sensitive), as stored.
        wrong_case = self.invoke_ok(
            "search-passages", "--query", "retrieval", "--section", "method"
        )["data"]
        self.assertEqual(wrong_case["total"], 0)
        self.assertEqual(wrong_case["results"], [])
        unknown = self.invoke_ok(
            "search-passages",
            "--query",
            "retrieval",
            "--work-id",
            "00000000-0000-0000-0000-000000000000",
        )["data"]
        self.assertEqual(unknown["total"], 0)
        self.assertEqual(unknown["results"], [])
        absent_section = self.invoke_ok(
            "search-passages", "--query", "retrieval", "--section", "No Such Section"
        )["data"]
        self.assertEqual(absent_section["total"], 0)
        self.assertEqual(absent_section["results"], [])

    def test_k_limits_results_and_must_be_an_integer_in_range(self):
        for index, text in enumerate(
            ("retrieval one.", "retrieval two.", "retrieval three.")
        ):
            self.ingest(
                (self.w1, self.w2, self.w3)[index],
                "k-%d.html" % index,
                "<p>" + text + "</p>\n",
            )
        full = self.invoke_ok("search-passages", "--query", "retrieval")["data"]
        self.assertEqual(full["k"], 5)
        self.assertEqual(full["total"], 3)
        self.assertEqual(len(full["results"]), 3)
        one = self.invoke_ok("search-passages", "--query", "retrieval", "--k", "1")["data"]
        self.assertEqual(one["k"], 1)
        self.assertEqual(one["total"], 3)
        self.assertEqual(len(one["results"]), 1)
        self.assertEqual(one["results"], full["results"][:1])
        two = self.invoke_ok("search-passages", "--query", "retrieval", "--k", "2")["data"]
        self.assertEqual(two["results"], full["results"][:2])
        hundred = self.invoke_ok(
            "search-passages", "--query", "retrieval", "--k", "100"
        )["data"]
        self.assertEqual(hundred["k"], 100)
        self.assertEqual(len(hundred["results"]), 3)
        for bad in ("0", "-1", "101", "1000"):
            with self.subTest(k=bad):
                payload = self.invoke_error(
                    "search-passages", "--query", "retrieval", "--k", bad
                )
                self.assertEqual(payload["errors"][0]["code"], "invalid_k")
        not_integer = self.invoke_error(
            "search-passages", "--query", "retrieval", "--k", "abc"
        )
        self.assertEqual(not_integer["errors"][0]["code"], "usage_error")

    def test_missing_empty_tokenless_queries_and_blank_filters_are_enveloped_errors(self):
        self.assertEqual(
            self.invoke_error("search-passages")["errors"][0]["code"], "usage_error"
        )
        missing_value = self.invoke_error("search-passages", "--query")
        self.assertEqual(missing_value["errors"][0]["code"], "usage_error")
        for query in ("", "   ", "***", "\u2014 \u2014"):
            with self.subTest(query=query):
                payload = self.invoke_error("search-passages", "--query", query)
                self.assertEqual(payload["errors"][0]["code"], "invalid_query")
        blank_work = self.invoke_error(
            "search-passages", "--query", "retrieval", "--work-id", "   "
        )
        self.assertEqual(blank_work["errors"][0]["code"], "invalid_work_id")
        blank_section = self.invoke_error(
            "search-passages", "--query", "retrieval", "--section", "\t"
        )
        self.assertEqual(blank_section["errors"][0]["code"], "invalid_section")

    def test_no_matches_returns_an_empty_result_and_leaves_the_catalogue_untouched(self):
        self.ingest(self.w1, "only.html", "<h1>Intro</h1>\n<p>retrieval alpha.</p>\n")
        tables = ("works", "work_aliases", "document_versions", "passages", "active_versions")
        before = {table: self.query("SELECT COUNT(*) FROM " + table)[0][0] for table in tables}
        data = self.invoke_ok(
            "search-passages", "--query", "notpresentanywhere"
        )["data"]
        self.assertEqual(data["query"], "notpresentanywhere")
        self.assertEqual(data["k"], 5)
        self.assertIsNone(data["work_id"])
        self.assertIsNone(data["section"])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["results"], [])
        after = {table: self.query("SELECT COUNT(*) FROM " + table)[0][0] for table in tables}
        self.assertEqual(after, before)

    def test_malicious_fts_and_sql_input_is_data_and_leaves_the_database_unchanged(self):
        self.ingest(
            self.w1,
            "malicious.html",
            "<h1>Intro</h1>\n<p>agent memory retrieval needle canary.</p>\n",
        )
        tables = ("works", "work_aliases", "document_versions", "passages", "active_versions")
        before = {table: self.query("SELECT COUNT(*) FROM " + table)[0][0] for table in tables}
        before_schema = self.query(
            "SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'trigger') ORDER BY name"
        )
        payloads = [
            '" OR "1"="1',
            'agent" OR "memory',
            "NEAR(agent memory, 2)",
            "agent* AND NOT memory",
            "text:agent",
            '{"text"}: agent',
            "'; DROP TABLE passages; --",
            '") UNION SELECT 1,2,3 --',
            "^agent",
            "agent OR",
            "(" * 40,
            "\\",
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                proc = self.run_arle("search-passages", "--query", payload)
                self.assertIn(
                    proc.returncode, (0, 1), msg="stdout:\n" + proc.stdout + "\nstderr:\n" + proc.stderr
                )
                envelope = json.loads(proc.stdout)
                self.assertEqual(envelope["schema_version"], "1.0")
                if proc.returncode == 0:
                    self.assertEqual(envelope["errors"], [])
                    self.assertIn("results", envelope["data"])
                else:
                    self.assertEqual(envelope["errors"][0]["code"], "invalid_query")
        for option in ("--work-id", "--section"):
            with self.subTest(option=option):
                data = self.invoke_ok(
                    "search-passages", "--query", "agent", option, "' OR 1=1 --"
                )["data"]
                self.assertEqual(data["total"], 0)
                self.assertEqual(data["results"], [])
        after = {table: self.query("SELECT COUNT(*) FROM " + table)[0][0] for table in tables}
        self.assertEqual(after, before)
        self.assertEqual(
            self.query(
                "SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'trigger') ORDER BY name"
            ),
            before_schema,
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 1)

    def test_a_new_version_updates_the_active_index_and_old_versions_stay_readable(self):
        old_html = "<h1>Old</h1>\n<p>obsoleteunique sharedword.</p>\n"
        old_path = self.write_document("old.html", old_html)
        old = self.invoke_ok(
            "ingest", "--work-id", self.w1, "--input", str(old_path)
        )["data"]
        old_version = old["version"]["version_id"]
        old_passage = old["passages"][0]["passage_id"]
        initial = self.invoke_ok(
            "search-passages", "--query", "obsoleteunique"
        )["data"]
        self.assertEqual(initial["total"], 1)
        self.assertEqual(initial["results"][0]["version_id"], old_version)

        new_html = "<h1>New</h1>\n<p>freshunique sharedword.</p>\n"
        new = self.ingest(self.w1, "new.html", new_html)
        self.assertIs(new["created"], True)
        new_version = new["version"]["version_id"]
        self.assertNotEqual(new_version, old_version)
        self.assertEqual(
            self.invoke_ok("search-passages", "--query", "obsoleteunique")["data"]["total"],
            0,
        )
        fresh = self.invoke_ok("search-passages", "--query", "freshunique")["data"]
        self.assertEqual(fresh["total"], 1)
        self.assertEqual(fresh["results"][0]["version_id"], new_version)
        self.assertEqual(
            fresh["results"][0]["passage_id"], new["passages"][0]["passage_id"]
        )
        shared = self.invoke_ok("search-passages", "--query", "sharedword")["data"]
        self.assertEqual(shared["total"], 1)
        self.assertEqual(shared["results"][0]["version_id"], new_version)
        self.assertEqual(
            [row[0] for row in self.query(
                "SELECT version_id FROM active_versions WHERE work_id = ?", (self.w1,)
            )],
            [new_version],
        )

        # Re-ingesting an existing, no-longer-active version is idempotent and
        # does not make it active again.
        again = self.invoke_ok(
            "ingest", "--work-id", self.w1, "--input", str(old_path)
        )["data"]
        self.assertIs(again["created"], False)
        self.assertEqual(
            self.invoke_ok("search-passages", "--query", "freshunique")["data"]["total"], 1
        )
        self.assertEqual(
            self.invoke_ok("search-passages", "--query", "obsoleteunique")["data"]["total"], 0
        )
        self.assertEqual(
            [row[0] for row in self.query(
                "SELECT version_id FROM active_versions WHERE work_id = ?", (self.w1,)
            )],
            [new_version],
        )

        # T10 by-id reads keep working for the historical version.
        listing = self.invoke_ok("list-passages", "--version-id", old_version)["data"]
        self.assertEqual(listing["passage_count"], 1)
        detail = self.invoke_ok("get-passage", "--passage-id", old_passage)["data"]
        self.assertEqual(detail["passage"]["text"], "obsoleteunique sharedword.")

    def test_failed_new_version_ingest_rolls_back_the_active_marker_and_index(self):
        first = self.ingest(self.w1, "stable.html", "<p>stableold oldword.</p>\n")
        connection = sqlite3.connect(self.db)
        try:
            connection.execute(
                "CREATE TRIGGER fail_second_passage BEFORE INSERT ON passages "
                "WHEN NEW.ordinal = 2 BEGIN "
                "SELECT RAISE(ABORT, 'injected passage failure'); END"
            )
            connection.commit()
        finally:
            connection.close()
        bad_html = "<h1>Bad</h1>\n<p>newterm one.</p>\n<p>newterm two.</p>\n"
        bad_path = self.write_document("bad.html", bad_html)
        failed = self.invoke_error(
            "ingest", "--work-id", self.w1, "--input", str(bad_path)
        )
        self.assertEqual(failed["errors"][0]["code"], "database_error")
        self.assertIn("injected passage failure", failed["errors"][0]["message"])
        stable = self.invoke_ok("search-passages", "--query", "oldword")["data"]
        self.assertEqual(stable["total"], 1)
        self.assertEqual(
            stable["results"][0]["version_id"], first["version"]["version_id"]
        )
        self.assertEqual(
            self.invoke_ok("search-passages", "--query", "newterm")["data"]["total"],
            0,
        )
        self.assertEqual(
            [row[0] for row in self.query(
                "SELECT version_id FROM active_versions WHERE work_id = ?", (self.w1,)
            )],
            [first["version"]["version_id"]],
        )
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("DROP TRIGGER fail_second_passage")
            connection.commit()
        finally:
            connection.close()
        retried = self.invoke_ok(
            "ingest", "--work-id", self.w1, "--input", str(bad_path)
        )["data"]
        self.assertIs(retried["created"], True)
        hits = self.invoke_ok("search-passages", "--query", "newterm")["data"]
        self.assertEqual(hits["total"], 2)
        self.assertEqual(
            {hit["version_id"] for hit in hits["results"]},
            {retried["version"]["version_id"]},
        )
        self.assertEqual(
            self.invoke_ok("search-passages", "--query", "oldword")["data"]["total"], 0
        )

    def test_ledger_fts5_unicode61_backfill_and_integrity_check_follow_ingest(self):
        self.ingest(self.w1, "ledger.html", "<h1>Intro</h1>\n<p>retrieval ledgerword.</p>\n")
        ledger = [
            tuple(row)
            for row in self.query(
                "SELECT version, name FROM schema_migrations ORDER BY version"
            )
        ]
        self.assertEqual(
            ledger,
            [
                ("0001", "0001_initial"),
                ("0010", "0010_passages"),
                ("0011", "0011_passage_search"),
                ("0020", "0020_repo_import"),
                ("0021", "0021_claim_verification"),
                ("0022", "0022_research"),
                ("0023", "0023_runs"),
            ],
        )
        schema = self.query(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'passage_fts'"
        )[0][0].lower()
        self.assertIn("fts5", schema)
        self.assertIn("unicode61", schema)
        self.assertIn("passages", schema)
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM active_versions")[0][0],
            1,
        )
        connection = sqlite3.connect(self.db)
        try:
            connection.execute(
                "INSERT INTO passage_fts(passage_fts) VALUES('integrity-check')"
            )
            connection.commit()
        finally:
            connection.close()


class MigrationUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"

    def test_a_t10_database_is_upgraded_with_active_versions_and_fts_backfill(self):
        from arle.catalog import work_id_for_alias
        from arle.db import open_database
        from arle.document_store import get_passage, ingest_blocks
        from arle.migrations import apply_migrations
        from arle.parsers import ParsedBlock
        from arle.retrieval.bm25 import search_passages

        old_dir = self.tmp / "old-migrations"
        old_dir.mkdir()
        for name in ("0001_initial.py", "0010_passages.py"):
            shutil.copyfile(
                ROOT / "src" / "arle" / "migrations" / name, old_dir / name
            )
        work_id = work_id_for_alias("arxiv:2401.12010")
        other_work_id = work_id_for_alias("arxiv:2401.12011")
        connection = sqlite3.connect(self.db)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            self.assertEqual(
                apply_migrations(connection, old_dir), ["0001", "0010"]
            )
            for work, title in ((work_id, "Legacy Work"), (other_work_id, "Other Work")):
                connection.execute(
                    "INSERT INTO works (work_id, title) VALUES (?, ?)", (work, title)
                )
            connection.commit()
            block = lambda text: [
                ParsedBlock(
                    section="Legacy",
                    text=text,
                    locator={"format": "text", "line": 1, "column": 0},
                )
            ]
            first = ingest_blocks(
                connection,
                work_id,
                kind="text",
                sha256="a" * 64,
                blocks=block("legacyobsolete oldword"),
            )
            second = ingest_blocks(
                connection,
                work_id,
                kind="text",
                sha256="b" * 64,
                blocks=block("legacycurrent newword"),
            )
            other = ingest_blocks(
                connection,
                other_work_id,
                kind="text",
                sha256="c" * 64,
                blocks=block("singlelegacy otherword"),
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0],
                2,
            )
        finally:
            connection.close()

        connection = open_database(str(self.db))
        try:
            ledger = [
                tuple(row)
                for row in connection.execute(
                    "SELECT version, name FROM schema_migrations ORDER BY version"
                )
            ]
            self.assertEqual(
                ledger,
                [
                    ("0001", "0001_initial"),
                    ("0010", "0010_passages"),
                    ("0011", "0011_passage_search"),
                    ("0020", "0020_repo_import"),
                    ("0021", "0021_claim_verification"),
                    ("0022", "0022_research"),
                    ("0023", "0023_runs"),
                ],
            )
            active = {
                row[0]: row[1]
                for row in connection.execute(
                    "SELECT work_id, version_id FROM active_versions"
                )
            }
            self.assertEqual(
                active,
                {
                    work_id: second.version.version_id,
                    other_work_id: other.version.version_id,
                },
            )
            self.assertEqual(
                search_passages(connection, "legacycurrent").total, 1
            )
            current = search_passages(connection, "legacycurrent")
            self.assertEqual(
                current.hits[0].version_id, second.version.version_id
            )
            self.assertEqual(search_passages(connection, "legacyobsolete").total, 0)
            self.assertEqual(search_passages(connection, "singlelegacy").total, 1)
            # The historical passage is still readable by id (T10 behaviour).
            passage, version, _ = get_passage(
                connection, first.passages[0].passage_id
            )
            self.assertEqual(passage.text, "legacyobsolete oldword")
            self.assertEqual(version.version_id, first.version.version_id)
            connection.execute(
                "INSERT INTO passage_fts(passage_fts) VALUES('integrity-check')"
            )
            connection.commit()
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
