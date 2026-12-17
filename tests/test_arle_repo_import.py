"""End-to-end T07 tests: read-only import of repository papers and citation mappings.

Every SQLite database created here lives in a temporary directory.  The real
repository files are only read; mutation tests copy the repository into a
temporary directory first and never touch the checkout.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")
_DEFAULT_DB = object()


def _temporary_directory() -> Path:
    path = Path(tempfile.gettempdir()) / ("arle-t07-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _input_files(repo: Path) -> list[Path]:
    files = [
        repo / "papers.md",
        repo / "references" / "library.bib",
        repo / "references" / "paper-citekeys.json",
    ]
    files.extend(sorted((repo / "notes").rglob("*.md")))
    return files


def _snapshot(repo: Path) -> dict[str, str]:
    return {
        path.relative_to(repo).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in _input_files(repo)
    }


def _tracker_rows(repo: Path) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in (repo / "papers.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not cells or cells[0] == "ID" or set(cells[0]) == {"-"}:
            continue
        rows.append(cells)
    return rows


class RepoImportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"

    def run_arle(self, *args, db=_DEFAULT_DB):
        env = os.environ.copy()
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(SRC) + (os.pathsep + existing if existing else "")
        env.pop("ARLE_DB", None)
        command = [sys.executable, "-m", "arle"]
        if db is _DEFAULT_DB:
            command.extend(["--db", os.fspath(self.db)])
        elif db is not None:
            command.extend(["--db", os.fspath(db)])
        command.extend(str(arg) for arg in args)
        return subprocess.run(
            command,
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def invoke_ok(self, *args, db=_DEFAULT_DB):
        proc = self.run_arle(*args, db=db)
        self.assertEqual(
            proc.returncode, 0, msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["warnings"], [])
        return payload

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def snapshot_database(self):
        return {
            table: sorted(tuple(row) for row in self.query(f"SELECT * FROM {table}"))
            for table in ("works", "work_aliases", "work_citations", "schema_migrations")
        }

    def copy_repo(self) -> Path:
        """Copy only the tracked repository files into the temp directory.

        Local sandbox leftovers or build caches next to the checkout must never
        influence the import tests (and are not repository inputs).
        """
        destination = self.tmp / "repo-copy"
        listing = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z"],
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8")
        for relative in listing.split("\0"):
            if not relative:
                continue
            source = ROOT / relative
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return destination


class RepoImportAcceptanceTests(RepoImportTestCase):
    def test_import_real_repository_registers_30_works_and_30_citekeys(self):
        before = _snapshot(ROOT)
        rows = _tracker_rows(ROOT)
        self.assertEqual(len(rows), 30)
        statuses = Counter(cells[4] for cells in rows)
        self.assertEqual(dict(statuses), {"DEEP_READ": 4, "TO_READ": 26})
        mapping = json.loads(
            (ROOT / "references" / "paper-citekeys.json").read_text(encoding="utf-8")
        )

        payload = self.invoke_ok("import-repo", "--repo", ROOT)

        self.assertEqual(
            payload["data"],
            {
                "registered": 30,
                "unchanged": 0,
                "conflicts": 0,
                "applied": True,
                "total_works": 30,
                "total_citekeys": 30,
            },
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 30)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_citations")[0][0], 30)
        self.assertEqual(self.query("SELECT COUNT(DISTINCT citekey) FROM work_citations")[0][0], 30)
        self.assertEqual(
            self.query(
                "SELECT COUNT(*) FROM works "
                "WHERE repo_paper_id IS NOT NULL AND trim(repo_paper_id) <> ''"
            )[0][0],
            30,
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_aliases")[0][0], 41)

        ledger = self.query(
            "SELECT version, name FROM schema_migrations ORDER BY version"
        )
        self.assertIn(("0020", "0020_repo_import"), ledger)

        imported_mapping = dict(
            self.query(
                "SELECT w.repo_paper_id, c.citekey FROM works w "
                "JOIN work_citations c ON c.work_id = w.work_id"
            )
        )
        self.assertEqual(imported_mapping, mapping)
        self.assertEqual(set(imported_mapping), {cells[0] for cells in rows})

        ma001 = self.query(
            "SELECT w.work_id, w.title, w.year, c.citekey, c.bibtex "
            "FROM works w JOIN work_citations c ON c.work_id = w.work_id "
            "WHERE w.repo_paper_id = ?",
            ("MA-001",),
        )[0]
        self.assertEqual(ma001[1], "Why Do Multi-Agent LLM Systems Fail?")
        self.assertEqual(ma001[2], 2025)
        self.assertEqual(ma001[3], "cemri2025mast")
        self.assertEqual(
            ma001[0], str(uuid.uuid5(WORK_ID_NAMESPACE, "arxiv:2503.13657"))
        )
        self.assertEqual(
            self.query(
                "SELECT alias, is_canonical FROM work_aliases WHERE work_id = ? "
                "ORDER BY is_canonical DESC, alias",
                (ma001[0],),
            ),
            [("arxiv:2503.13657", 1)],
        )
        self.assertTrue(ma001[4].startswith("@article{cemri2025mast,"))
        self.assertIn("title = {Why Do Multi-Agent LLM Systems Fail?},", ma001[4])
        self.assertTrue(ma001[4].rstrip().endswith("}"))

        ma002 = self.query(
            "SELECT work_id FROM works WHERE repo_paper_id = ?", ("MA-002",)
        )[0][0]
        ma002_aliases = self.query(
            "SELECT alias FROM work_aliases WHERE work_id = ? "
            "ORDER BY is_canonical DESC, alias",
            (ma002,)
        )
        self.assertEqual(
            [row[0] for row in ma002_aliases],
            [
                "doi:10.18653/v1/2025.acl-long.421",
                "https://aclanthology.org/2025.acl-long.421",
            ],
        )
        self.assertEqual(
            ma002,
            str(uuid.uuid5(WORK_ID_NAMESPACE, "doi:10.18653/v1/2025.acl-long.421")),
        )

        self.assertEqual(_snapshot(ROOT), before)
        after_rows = _tracker_rows(ROOT)
        self.assertEqual(dict(Counter(cells[4] for cells in after_rows)), dict(statuses))
        self.assertEqual(len(after_rows), 30)


class RepoImportIdempotencyAndSearchTests(RepoImportTestCase):
    def test_second_import_is_unchanged_and_adds_no_rows(self):
        first = self.invoke_ok("import-repo", "--repo", ROOT)
        self.assertEqual(first["data"]["registered"], 30)
        before = self.snapshot_database()

        second = self.invoke_ok("import-repo", "--repo", ROOT)

        self.assertEqual(
            second["data"],
            {
                "registered": 0,
                "unchanged": 30,
                "conflicts": 0,
                "applied": True,
                "total_works": 30,
                "total_citekeys": 30,
            },
        )
        self.assertEqual(self.snapshot_database(), before)
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 30)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_citations")[0][0], 30)

    def test_search_after_import_finds_repo_id_title_and_citekey(self):
        self.invoke_ok("import-repo", "--repo", ROOT)

        by_repo_id = self.invoke_ok("search-papers", "--query", "MA-001")
        self.assertEqual(by_repo_id["data"]["total"], 1)
        work = by_repo_id["data"]["works"][0]
        self.assertEqual(work["repo_paper_id"], "MA-001")
        self.assertEqual(work["title"], "Why Do Multi-Agent LLM Systems Fail?")
        self.assertEqual(
            set(work), {"work_id", "title", "year", "aliases", "repo_paper_id"}
        )

        by_title = self.invoke_ok(
            "search-papers", "--query", "Why Do Multi-Agent LLM Systems Fail?"
        )
        self.assertEqual(by_title["data"]["total"], 1)
        self.assertEqual(by_title["data"]["works"][0]["work_id"], work["work_id"])

        by_citekey = self.invoke_ok("search-papers", "--query", "cemri2025mast")
        self.assertEqual(by_citekey["data"]["total"], 1)
        self.assertEqual(by_citekey["data"]["works"][0]["repo_paper_id"], "MA-001")

        by_title_fragment = self.invoke_ok("search-papers", "--query", "MultiAgentBench")
        self.assertEqual(by_title_fragment["data"]["total"], 1)
        self.assertEqual(
            by_title_fragment["data"]["works"][0]["repo_paper_id"], "MA-002"
        )

        by_other_citekey = self.invoke_ok(
            "search-papers", "--query", "zheng2026lifelongroadmap"
        )
        self.assertEqual(by_other_citekey["data"]["total"], 1)
        self.assertEqual(
            by_other_citekey["data"]["works"][0]["repo_paper_id"], "CL-001"
        )


class RepoImportConflictAndValidationTests(RepoImportTestCase):
    def seed_fixture(self, works):
        path = self.tmp / "fixture.json"
        path.write_text(json.dumps({"works": works}), encoding="utf-8")
        return self.invoke_ok("seed-fixture", "--fixture", path)

    def invoke_failed(self, *args, expect_data=False):
        proc = self.run_arle(*args)
        self.assertNotEqual(proc.returncode, 0, msg=proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertTrue(payload["errors"])
        self.assertEqual(payload["warnings"], [])
        for diagnostic in payload["errors"]:
            self.assertEqual(set(diagnostic), {"code", "message"})
            self.assertTrue(diagnostic["message"])
        if not expect_data:
            self.assertIsNone(payload["data"])
        return payload

    def test_alias_conflict_is_rejected_and_the_whole_import_rolls_back(self):
        self.seed_fixture(
            [
                {
                    "title": "Conflicting Fixture Work",
                    "year": 2024,
                    "aliases": ["https://aclanthology.org/2025.acl-long.421"],
                    "repo_paper_id": "ZZ-999",
                }
            ]
        )
        before_database = self.snapshot_database()
        before_repo = _snapshot(ROOT)

        payload = self.invoke_failed("import-repo", "--repo", ROOT, expect_data=True)

        self.assertEqual(payload["errors"][0]["code"], "import_conflict")
        messages = " ".join(error["message"] for error in payload["errors"])
        self.assertIn("aclanthology.org/2025.acl-long.421", messages)
        self.assertIn("alias", messages)
        data = payload["data"]
        self.assertEqual(data["conflicts"], 1)
        self.assertEqual(data["registered"], 29)
        self.assertEqual(data["unchanged"], 0)
        self.assertIs(data["applied"], False)
        self.assertEqual(data["total_works"], 1)
        self.assertEqual(data["total_citekeys"], 0)
        self.assertEqual(self.snapshot_database(), before_database)
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_aliases")[0][0], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_citations")[0][0], 0)
        self.assertEqual(
            self.query("SELECT title FROM works")[0][0], "Conflicting Fixture Work"
        )
        self.assertEqual(_snapshot(ROOT), before_repo)

    def test_repo_paper_id_owned_by_another_work_is_a_conflict(self):
        self.seed_fixture(
            [
                {
                    "title": "Another Fixture Work",
                    "year": 2024,
                    "aliases": ["arXiv:9999.99991"],
                    "repo_paper_id": "MA-001",
                }
            ]
        )

        payload = self.invoke_failed("import-repo", "--repo", ROOT, expect_data=True)

        self.assertEqual(payload["errors"][0]["code"], "import_conflict")
        self.assertIn(
            "repo_paper_id", " ".join(error["message"] for error in payload["errors"])
        )
        self.assertEqual(payload["data"]["conflicts"], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 1)

    def test_citekey_owned_by_another_work_is_a_conflict(self):
        seeded = self.seed_fixture(
            [
                {
                    "title": "Another Fixture Work",
                    "year": 2024,
                    "aliases": ["arXiv:9999.99992"],
                    "repo_paper_id": "ZZ-888",
                }
            ]
        )
        self.assertEqual(seeded["data"]["works_inserted"], 1)
        connection = sqlite3.connect(self.db)
        try:
            work_id = connection.execute(
                "SELECT work_id FROM works WHERE repo_paper_id = ?", ("ZZ-888",)
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO work_citations (work_id, citekey, bibtex) VALUES (?, ?, ?)",
                (work_id, "cemri2025mast", "@misc{cemri2025mast,}"),
            )
            connection.commit()
        finally:
            connection.close()

        payload = self.invoke_failed("import-repo", "--repo", ROOT, expect_data=True)

        self.assertEqual(payload["errors"][0]["code"], "import_conflict")
        self.assertIn(
            "citekey", " ".join(error["message"] for error in payload["errors"])
        )
        self.assertEqual(payload["data"]["conflicts"], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 1)

    def test_existing_work_with_the_same_alias_but_a_different_title_conflicts(self):
        self.seed_fixture(
            [
                {
                    "title": "Different Title",
                    "year": 2025,
                    "aliases": ["arXiv:2503.13657"],
                    "repo_paper_id": "MA-001",
                }
            ]
        )

        payload = self.invoke_failed("import-repo", "--repo", ROOT, expect_data=True)

        self.assertEqual(payload["errors"][0]["code"], "import_conflict")
        self.assertIn(
            "title", " ".join(error["message"] for error in payload["errors"])
        )
        self.assertEqual(payload["data"]["conflicts"], 1)
        self.assertEqual(
            self.query("SELECT title FROM works")[0][0], "Different Title"
        )

    def test_invalid_repo_record_is_rejected_before_the_database_is_opened(self):
        repo = self.copy_repo()
        tracker = repo / "papers.md"
        text = tracker.read_text(encoding="utf-8")
        changed = text.replace(
            "| RA-010 | RSI 与 Auto Research | arXiv 2026 |",
            "| RA-010 | RSI 与 Auto Research | arXiv |",
        )
        self.assertNotEqual(changed, text)
        tracker.write_text(changed, encoding="utf-8")
        before = _snapshot(repo)

        payload = self.invoke_failed("import-repo", "--repo", repo)

        self.assertEqual(payload["errors"][0]["code"], "invalid_repo")
        self.assertIn("year", payload["errors"][0]["message"])
        self.assertFalse(self.db.exists())
        self.assertEqual(_snapshot(repo), before)

    def test_bad_citekey_mapping_fails_repository_validation_without_writes(self):
        self.invoke_ok("import-repo", "--repo", ROOT)
        before = self.snapshot_database()
        repo = self.copy_repo()
        mapping_path = repo / "references" / "paper-citekeys.json"
        mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
        del mapping["RA-010"]
        mapping_path.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")

        payload = self.invoke_failed("import-repo", "--repo", repo)

        self.assertEqual(payload["errors"][0]["code"], "repo_validation_failed")
        self.assertIn("RA-010", payload["errors"][0]["message"])
        self.assertEqual(self.snapshot_database(), before)

    def test_database_error_mid_transaction_rolls_back_every_record(self):
        from arle.db import open_database

        connection = open_database(str(self.db))
        try:
            connection.execute(
                "CREATE TRIGGER reject_last_work BEFORE INSERT ON works "
                "WHEN NEW.repo_paper_id = 'RA-010' "
                "BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
            )
            connection.commit()
        finally:
            connection.close()

        payload = self.invoke_failed("import-repo", "--repo", ROOT)

        self.assertEqual(payload["errors"][0]["code"], "database_error")
        self.assertIn("injected failure", payload["errors"][0]["message"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_aliases")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_citations")[0][0], 0)

    def test_missing_repo_and_missing_argument_are_reported_cleanly(self):
        missing = self.invoke_failed(
            "import-repo", "--repo", self.tmp / "does-not-exist"
        )
        self.assertEqual(missing["errors"][0]["code"], "repo_unreadable")
        self.assertIn("does-not-exist", missing["errors"][0]["message"])

        no_argument = self.invoke_failed("import-repo")
        self.assertEqual(no_argument["errors"][0]["code"], "usage_error")


if __name__ == "__main__":
    unittest.main()
