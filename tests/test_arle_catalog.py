"""End-to-end tests for the T06 ARLE catalog and CLI.

Every SQLite database and fixture in this module lives in a temporary
directory.  No test performs network access or touches the real repository
catalog.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Frozen contract literals (see docs/arle-contract.md).  They are duplicated
# here rather than re-derived through the implementation under test.
WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")
ARXIV_2401_00001_ID = "33f69cfa-111c-5fad-becb-a235cf1b81ea"
ARXIV_2301_00002_ID = "74706787-bfc4-5e83-8a66-5965de9e876b"
ARXIV_2402_00003_ID = "0175aa6c-2988-5323-ae87-03518420e963"
ARXIV_2401_00004_ID = "cc20c8b4-525b-5732-ac5b-35ffdc50a466"

FIXTURE = {
    "schema_version": "1.0",
    "works": [
        {
            "title": "Zeta Agent Survey",
            "year": 2024,
            "aliases": ["arXiv:2401.00001", "doi:10.1000/zeta"],
            "repo_paper_id": "MA-001",
        },
        {
            "title": "alpha retrieval benchmarks",
            "year": 2023,
            "aliases": ["arXiv:2301.00002"],
            "repo_paper_id": "MA-002",
        },
        {
            "title": "Beta Agent Evaluation",
            "year": None,
            "aliases": ["arXiv:2402.00003"],
            "repo_paper_id": None,
        },
    ],
}

_DEFAULT_DB = object()


def _temporary_directory() -> Path:
    """Create a temp directory without tempfile.mkdtemp's 0o700 mode.

    Some Windows sandboxes deny the restricted process access to a 0o700
    directory it has just created.  os.mkdir with the default mode works
    there and still keeps every database under the system temp root.
    """
    path = Path(tempfile.gettempdir()) / ("arle-t06-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


class ArleCliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self.fixture_path = self.tmp / "fixture.json"

    # --- helpers ---------------------------------------------------------
    def write_fixture(self, payload, path=None):
        target = Path(path) if path is not None else self.fixture_path
        if isinstance(payload, str):
            target.write_text(payload, encoding="utf-8")
        else:
            target.write_text(json.dumps(payload), encoding="utf-8")
        return target

    def run_arle(self, *args, db=_DEFAULT_DB, env=None):
        env_vars = os.environ.copy()
        existing_pythonpath = env_vars.get("PYTHONPATH")
        env_vars["PYTHONPATH"] = str(SRC) + (
            os.pathsep + existing_pythonpath if existing_pythonpath else ""
        )
        env_vars.pop("ARLE_DB", None)
        if env:
            env_vars.update(env)
        command = [sys.executable, "-m", "arle"]
        if db is not _DEFAULT_DB:
            if db is not None:
                command.extend(["--db", os.fspath(db)])
        else:
            command.extend(["--db", os.fspath(self.db)])
        command.extend(str(arg) for arg in args)
        return subprocess.run(
            command,
            cwd=str(self.tmp),
            env=env_vars,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def run_arle_bytes(self, *args, db=_DEFAULT_DB, env=None):
        env_vars = os.environ.copy()
        existing_pythonpath = env_vars.get("PYTHONPATH")
        env_vars["PYTHONPATH"] = str(SRC) + (
            os.pathsep + existing_pythonpath if existing_pythonpath else ""
        )
        env_vars.pop("ARLE_DB", None)
        if env:
            env_vars.update(env)
        command = [sys.executable, "-m", "arle"]
        if db is not _DEFAULT_DB:
            if db is not None:
                command.extend(["--db", os.fspath(db)])
        else:
            command.extend(["--db", os.fspath(self.db)])
        command.extend(str(arg) for arg in args)
        return subprocess.run(
            command,
            cwd=str(self.tmp),
            env=env_vars,
            capture_output=True,
        )

    def invoke_ok(self, *args, db=_DEFAULT_DB, env=None):
        proc = self.run_arle(*args, db=db, env=env)
        self.assertEqual(
            proc.returncode, 0, msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(
            set(payload), {"schema_version", "data", "warnings", "errors"}
        )
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(payload["errors"], [])
        return payload

    def invoke_error(self, *args, db=_DEFAULT_DB, env=None):
        proc = self.run_arle(*args, db=db, env=env)
        self.assertNotEqual(
            proc.returncode,
            0,
            msg="expected failure but got stdout:\n" + proc.stdout,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(
            set(payload), {"schema_version", "data", "warnings", "errors"}
        )
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["warnings"], [])
        self.assertTrue(payload["errors"], msg="error envelope must explain the failure")
        self.assertIsNone(payload["data"])
        for diagnostic in payload["errors"]:
            self.assertEqual(set(diagnostic), {"code", "message"})
            self.assertIsInstance(diagnostic["code"], str)
            self.assertTrue(diagnostic["message"])
        return payload

    def seed(self, payload=None, db=_DEFAULT_DB):
        path = self.write_fixture(FIXTURE if payload is None else payload)
        return self.invoke_ok("seed-fixture", "--fixture", path, db=db)

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    # --- acceptance criteria --------------------------------------------
    def test_empty_catalog_search_returns_empty_success_envelope(self):
        payload = self.invoke_ok("search-papers", "--query", "anything")
        self.assertEqual(
            payload["data"],
            {"query": "anything", "limit": 20, "total": 0, "works": []},
        )
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(payload["errors"], [])
        self.assertTrue(self.db.is_file())
        ledger = [
            tuple(row)
            for row in self.query(
                "SELECT version, name FROM schema_migrations ORDER BY version"
            )
        ]
        # The initial migration stays first and intact; later tickets append
        # their own numbered migrations (T10 adds 0010_passages).
        self.assertEqual(ledger[0], ("0001", "0001_initial"))
        self.assertIn(("0010", "0010_passages"), ledger)

    def test_seed_then_search_hits_title_and_identifiers(self):
        seeded = self.seed(FIXTURE)
        self.assertEqual(
            seeded["data"],
            {
                "works_inserted": 3,
                "works_existing": 0,
                "aliases_inserted": 4,
                "aliases_existing": 0,
                "total_works": 3,
            },
        )

        by_title = self.invoke_ok("search-papers", "--query", "Agent")
        self.assertEqual(by_title["data"]["total"], 2)
        self.assertEqual(
            [work["title"] for work in by_title["data"]["works"]],
            ["Beta Agent Evaluation", "Zeta Agent Survey"],
        )

        beta, zeta = by_title["data"]["works"]
        self.assertEqual(set(zeta), {"work_id", "title", "year", "aliases", "repo_paper_id"})
        self.assertEqual(
            zeta,
            {
                "work_id": ARXIV_2401_00001_ID,
                "title": "Zeta Agent Survey",
                "year": 2024,
                "aliases": ["arxiv:2401.00001", "doi:10.1000/zeta"],
                "repo_paper_id": "MA-001",
            },
        )
        self.assertEqual(zeta["work_id"], str(uuid.uuid5(WORK_ID_NAMESPACE, "arxiv:2401.00001")))
        self.assertEqual(beta["work_id"], ARXIV_2402_00003_ID)
        self.assertIsNone(beta["year"])
        self.assertIsNone(beta["repo_paper_id"])
        self.assertEqual(beta["aliases"], ["arxiv:2402.00003"])

        by_work_id = self.invoke_ok(
            "search-papers", "--query", ARXIV_2401_00001_ID
        )
        self.assertEqual(by_work_id["data"]["total"], 1)
        self.assertEqual(by_work_id["data"]["works"], [zeta])

        by_repo_id = self.invoke_ok("search-papers", "--query", "MA-002")
        self.assertEqual(by_repo_id["data"]["total"], 1)
        self.assertEqual(by_repo_id["data"]["works"][0]["work_id"], ARXIV_2301_00002_ID)

        for query in ("doi:10.1000/zeta", "arXiv:2301.00002", "2402.00003"):
            with self.subTest(query=query):
                hit = self.invoke_ok("search-papers", "--query", query)
                self.assertEqual(hit["data"]["total"], 1, msg=hit)

    def test_search_ordering_is_deterministic_and_limit_is_applied(self):
        self.seed(FIXTURE)
        first_raw = self.run_arle("search-papers", "--query", "agent")
        second_raw = self.run_arle("search-papers", "--query", "agent")
        self.assertEqual(first_raw.returncode, 0, msg=first_raw.stderr)
        self.assertEqual(first_raw.stdout, second_raw.stdout)

        first = json.loads(first_raw.stdout)["data"]
        self.assertEqual(first["limit"], 20)
        self.assertEqual(first["total"], 2)
        self.assertEqual(
            [work["title"] for work in first["works"]],
            ["Beta Agent Evaluation", "Zeta Agent Survey"],
        )

        # Insertion order must not influence the response.
        reversed_fixture = {"works": list(reversed(FIXTURE["works"]))}
        reversed_path = self.write_fixture(reversed_fixture, self.tmp / "reversed.json")
        other_db = self.tmp / "other.sqlite"
        self.invoke_ok("seed-fixture", "--fixture", reversed_path, db=other_db)
        reversed_data = self.invoke_ok(
            "search-papers", "--query", "agent", db=other_db
        )["data"]
        self.assertEqual(reversed_data["works"], first["works"])

        limited = self.invoke_ok(
            "search-papers", "--query", "agent", "--limit", "1"
        )["data"]
        self.assertEqual(limited["limit"], 1)
        self.assertEqual(limited["total"], 2)
        self.assertEqual(limited["works"], first["works"][:1])

        exact = self.invoke_ok(
            "search-papers", "--query", "agent", "--limit", "2"
        )["data"]
        self.assertEqual(exact["works"], first["works"])

    def test_repeated_seed_is_idempotent(self):
        self.seed(FIXTURE)
        works_before = self.query(
            "SELECT work_id, title, year, repo_paper_id FROM works ORDER BY work_id"
        )
        aliases_before = self.query(
            "SELECT alias, work_id, is_canonical FROM work_aliases ORDER BY alias"
        )
        again = self.invoke_ok("seed-fixture", "--fixture", self.fixture_path)
        self.assertEqual(
            again["data"],
            {
                "works_inserted": 0,
                "works_existing": 3,
                "aliases_inserted": 0,
                "aliases_existing": 4,
                "total_works": 3,
            },
        )
        self.assertEqual(
            self.query(
                "SELECT work_id, title, year, repo_paper_id FROM works ORDER BY work_id"
            ),
            works_before,
        )
        self.assertEqual(
            self.query(
                "SELECT alias, work_id, is_canonical FROM work_aliases ORDER BY alias"
            ),
            aliases_before,
        )

    def test_catalog_survives_reopening_the_database(self):
        self.seed(FIXTURE)
        before = self.invoke_ok("search-papers", "--query", "Agent")
        connection = sqlite3.connect(self.db)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM works").fetchone()[0], 3)
        finally:
            connection.close()
        after = self.invoke_ok("search-papers", "--query", "Agent")
        self.assertEqual(after, before)

    def test_adding_an_alias_does_not_change_the_work_id(self):
        base = {
            "works": [
                {
                    "title": "Alias Growth Work",
                    "year": 2025,
                    "aliases": ["arXiv:2401.00004"],
                    "repo_paper_id": "RA-009",
                }
            ]
        }
        self.seed(base)
        first = self.invoke_ok("search-papers", "--query", "arxiv:2401.00004")["data"]["works"][0]
        self.assertEqual(first["work_id"], ARXIV_2401_00004_ID)

        grown = {
            "works": [
                {
                    "title": "Alias Growth Work",
                    "year": 2025,
                    "aliases": ["arXiv:2401.00004", "New Alias:2025"],
                    "repo_paper_id": "RA-009",
                }
            ]
        }
        report = self.seed(grown)
        self.assertEqual(
            report["data"],
            {
                "works_inserted": 0,
                "works_existing": 1,
                "aliases_inserted": 1,
                "aliases_existing": 1,
                "total_works": 1,
            },
        )
        by_new_alias = self.invoke_ok("search-papers", "--query", "new alias:2025")["data"]
        self.assertEqual(by_new_alias["total"], 1)
        self.assertEqual(by_new_alias["works"][0]["work_id"], first["work_id"])
        self.assertEqual(
            by_new_alias["works"][0]["aliases"],
            ["arxiv:2401.00004", "new alias:2025"],
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 1)

    def test_conflicting_alias_rolls_back_the_whole_seed(self):
        self.seed({"works": [{"title": "Existing Work", "aliases": ["arxiv:2401.00001"]}]})
        conflicting = {
            "works": [
                {"title": "Fresh Work", "year": 2020, "aliases": ["arxiv:2409.99999"]},
                {
                    "title": "Collision Work",
                    "aliases": ["arxiv:2408.88888", "arXiv:2401.00001"],
                },
            ]
        }
        payload = self.invoke_error(
            "seed-fixture",
            "--fixture",
            self.write_fixture(conflicting, self.tmp / "conflict.json"),
        )
        self.assertEqual(payload["errors"][0]["code"], "seed_conflict")
        self.assertIn("arxiv:2401.00001", payload["errors"][0]["message"])
        self.assertEqual(
            [row[0] for row in self.query("SELECT title FROM works ORDER BY title")],
            ["Existing Work"],
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM work_aliases")[0][0], 1)
        self.assertEqual(
            self.invoke_ok("search-papers", "--query", "fresh work")["data"]["total"], 0
        )

    def test_conflicting_work_metadata_is_rejected_without_overwrite(self):
        original = {
            "title": "Original Title",
            "year": 2024,
            "aliases": ["arxiv:2401.00001"],
            "repo_paper_id": "MA-001",
        }
        self.seed({"works": [original]})
        for field, value in (
            ("title", "Changed Title"),
            ("year", 2025),
            ("repo_paper_id", "MA-002"),
        ):
            with self.subTest(field=field):
                changed = dict(original)
                changed[field] = value
                payload = self.invoke_error(
                    "seed-fixture",
                    "--fixture",
                    self.write_fixture({"works": [changed]}),
                )
                self.assertEqual(payload["errors"][0]["code"], "seed_conflict")
        rows = self.query("SELECT title, year, repo_paper_id FROM works")
        self.assertEqual([tuple(row) for row in rows], [("Original Title", 2024, "MA-001")])

    def test_repo_paper_id_is_unique_across_works(self):
        self.seed(
            {"works": [{"title": "First", "aliases": ["arxiv:2401.00001"], "repo_paper_id": "MA-001"}]}
        )
        payload = self.invoke_error(
            "seed-fixture",
            "--fixture",
            self.write_fixture(
                {"works": [{"title": "Second", "aliases": ["arxiv:2401.00002"], "repo_paper_id": "MA-001"}]}
            ),
        )
        self.assertEqual(payload["errors"][0]["code"], "seed_conflict")
        self.assertEqual(self.query("SELECT COUNT(*) FROM works")[0][0], 1)

    def test_bad_fixture_inputs_fail_clearly_and_write_nothing(self):
        cases = [
            ("invalid json", "{not json"),
            ("top-level array", []),
            ("missing works", {"schema_version": "1.0"}),
            ("wrong schema_version", {"schema_version": "2.0", "works": []}),
            ("unknown top-level field", {"works": [], "source": "https://example.invalid"}),
            ("missing title", {"works": [{"aliases": ["a"]}]}),
            ("blank title", {"works": [{"title": "  ", "aliases": ["a"]}]}),
            ("string year", {"works": [{"title": "T", "year": "2024", "aliases": ["a"]}]}),
            ("bool year", {"works": [{"title": "T", "year": True, "aliases": ["a"]}]}),
            ("out-of-range year", {"works": [{"title": "T", "year": 99, "aliases": ["a"]}]}),
            ("aliases missing", {"works": [{"title": "T"}]}),
            ("aliases empty", {"works": [{"title": "T", "aliases": []}]}),
            ("aliases not a list", {"works": [{"title": "T", "aliases": "a"}]}),
            ("alias not a string", {"works": [{"title": "T", "aliases": [1]}]}),
            ("blank alias", {"works": [{"title": "T", "aliases": ["   "]}]}),
            (
                "duplicate normalized alias",
                {"works": [{"title": "T", "aliases": ["arXiv:1", " arxiv:1 "]}]},
            ),
            (
                "unknown work field",
                {"works": [{"title": "T", "aliases": ["a"], "work_id": "spoofed"}]},
            ),
            (
                "blank repo_paper_id",
                {"works": [{"title": "T", "aliases": ["a"], "repo_paper_id": " "}]},
            ),
        ]
        for name, payload in cases:
            with self.subTest(case=name):
                path = self.write_fixture(payload, self.tmp / "bad.json")
                error = self.invoke_error("seed-fixture", "--fixture", path)
                self.assertEqual(error["errors"][0]["code"], "invalid_fixture")
        self.assertEqual(
            self.invoke_ok("search-papers", "--query", "t")["data"]["total"], 0
        )

        missing = self.invoke_error(
            "seed-fixture", "--fixture", str(self.tmp / "does-not-exist.json")
        )
        self.assertEqual(missing["errors"][0]["code"], "fixture_unreadable")

    def test_fixture_accepts_utf8_with_bom(self):
        path = self.tmp / "bom.json"
        data = json.dumps({"works": [{"title": "BOM Work", "aliases": ["bom:1"]}]})
        path.write_bytes(b"\xef\xbb\xbf" + data.encode("utf-8"))
        self.invoke_ok("seed-fixture", "--fixture", path)
        self.assertEqual(
            self.invoke_ok("search-papers", "--query", "bom work")["data"]["total"], 1
        )

    def test_explicit_db_or_environment_is_required_and_cli_wins(self):
        no_db = self.invoke_error(
            "search-papers", "--query", "x", db=None
        )
        self.assertEqual(no_db["errors"][0]["code"], "database_not_configured")

        self.seed(FIXTURE)
        seeded_via_env = self.run_arle(
            "seed-fixture", "--fixture", self.fixture_path, db=None,
            env={"ARLE_DB": str(self.db)},
        )
        self.assertEqual(seeded_via_env.returncode, 0, msg=seeded_via_env.stdout + seeded_via_env.stderr)
        via_env = self.run_arle(
            "search-papers", "--query", "Agent", db=None,
            env={"ARLE_DB": str(self.db)},
        )
        self.assertEqual(via_env.returncode, 0)
        self.assertEqual(json.loads(via_env.stdout)["data"]["total"], 2)

        other_db = self.tmp / "other.sqlite"
        self.invoke_ok(
            "seed-fixture",
            "--fixture",
            self.write_fixture(
                {"works": [{"title": "Other Title", "aliases": ["other:1"]}]},
                self.tmp / "other.json",
            ),
            db=other_db,
        )
        explicit = self.invoke_ok(
            "search-papers", "--query", "Agent", db=self.db, env={"ARLE_DB": str(other_db)}
        )
        self.assertEqual(explicit["data"]["total"], 2)
        self.assertEqual(
            self.invoke_ok(
                "search-papers", "--query", "Other Title", db=self.db,
                env={"ARLE_DB": str(other_db)},
            )["data"]["total"],
            0,
        )

    def test_database_inside_a_git_worktree_is_refused(self):
        repo = self.tmp / "fake-repo"
        (repo / ".git").mkdir(parents=True)
        target = repo / "nested" / "arle.sqlite"
        payload = self.invoke_error("search-papers", "--query", "x", db=target)
        self.assertEqual(payload["errors"][0]["code"], "database_in_git_repo")
        self.assertFalse(target.exists())
        self.assertFalse(target.parent.exists())

        worktree = self.tmp / "fake-worktree"
        worktree.mkdir()
        (worktree / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        target2 = worktree / "arle.sqlite"
        payload = self.invoke_error("search-papers", "--query", "x", db=target2)
        self.assertEqual(payload["errors"][0]["code"], "database_in_git_repo")
        self.assertFalse(target2.exists())

    def test_search_argument_errors_are_json_and_nonzero(self):
        self.seed(FIXTURE)
        cases = [
            ("missing query", ("search-papers",), "usage_error"),
            ("empty query", ("search-papers", "--query", ""), "invalid_query"),
            ("whitespace query", ("search-papers", "--query", "   "), "invalid_query"),
            ("zero limit", ("search-papers", "--query", "agent", "--limit", "0"), "invalid_limit"),
            ("negative limit", ("search-papers", "--query", "agent", "--limit", "-1"), "invalid_limit"),
            ("oversize limit", ("search-papers", "--query", "agent", "--limit", "1001"), "invalid_limit"),
            ("non-integer limit", ("search-papers", "--query", "agent", "--limit", "abc"), "usage_error"),
            ("unknown command", ("no-such-command",), "usage_error"),
        ]
        for name, args, expected_code in cases:
            with self.subTest(case=name):
                payload = self.invoke_error(*args)
                self.assertEqual(payload["errors"][0]["code"], expected_code)

    def test_non_ascii_search_envelope_is_utf8_with_cp1252_stdout(self):
        self.seed({"works": [{"title": "中文 Agent 研究", "aliases": ["unicode:1"]}]})
        proc = self.run_arle_bytes(
            "search-papers", "--query", "agent",
            env={"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", "replace"))
        text = proc.stdout.decode("utf-8")
        payload = json.loads(text)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["data"]["works"][0]["title"], "中文 Agent 研究")
        self.assertEqual(text.count("\n"), 1)

    def test_non_ascii_error_envelope_is_utf8_with_cp1252_stdout(self):
        self.seed({"works": [{"title": "Base Work", "aliases": ["中文别名"]}]})
        conflict = self.write_fixture(
            {"works": [{"title": "Collision Work", "aliases": ["other:alias", "中文别名"]}]}
        )
        proc = self.run_arle_bytes(
            "seed-fixture", "--fixture", conflict,
            env={"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
        )
        self.assertNotEqual(proc.returncode, 0)
        text = proc.stdout.decode("utf-8")
        payload = json.loads(text)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["errors"][0]["code"], "seed_conflict")
        self.assertIn("中文别名", payload["errors"][0]["message"])
        self.assertEqual(text.count("\n"), 1)

    def test_command_modules_are_discovered_without_editing_the_cli(self):
        import importlib

        from arle import cli

        package = "probe_commands_" + uuid.uuid4().hex
        package_dir = self.tmp / package
        package_dir.mkdir()
        (package_dir / "__init__.py").write_text("", encoding="utf-8")
        (package_dir / "probe.py").write_text(
            "def register(subparsers):\n"
            "    parser = subparsers.add_parser('probe-command')\n"
            "    parser.set_defaults(handler=lambda args: None)\n",
            encoding="utf-8",
        )
        sys.path.insert(0, str(self.tmp))
        importlib.invalidate_caches()
        try:
            parser = cli.build_parser(command_package=package)
            args = parser.parse_args(["--db", str(self.db), "probe-command"])
            self.assertEqual(args.command, "probe-command")
            self.assertTrue(callable(args.handler))

            builtin = cli.build_parser()
            search_args = builtin.parse_args(["--db", str(self.db), "search-papers", "--query", "x"])
            self.assertEqual(search_args.command, "search-papers")
            self.assertTrue(callable(search_args.handler))
            seed_args = builtin.parse_args(["--db", str(self.db), "seed-fixture", "--fixture", "x"])
            self.assertEqual(seed_args.command, "seed-fixture")
            self.assertTrue(callable(seed_args.handler))
        finally:
            sys.path.remove(str(self.tmp))
            for module_name in list(sys.modules):
                if module_name == package or module_name.startswith(package + "."):
                    del sys.modules[module_name]
            importlib.invalidate_caches()


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.migrations_dir = self.tmp / "migrations"
        self.migrations_dir.mkdir()
        from arle import migrations

        self.migrations = migrations

    def write_migration(self, name, sql):
        path = self.migrations_dir / Path(name).with_suffix(".py").name
        stem = path.stem
        version = stem.split("_", 1)[0]
        path.write_text(
            f"VERSION = {version!r}\nNAME = {stem!r}\nSQL = {sql!r}\n",
            encoding="utf-8",
        )
        return path

    def connect(self):
        connection = sqlite3.connect(self.tmp / "migrations.sqlite")
        self.addCleanup(connection.close)
        return connection

    def test_migrations_run_in_prefix_order_with_a_ledger(self):
        import hashlib

        first_sql = "CREATE TABLE first (id INTEGER PRIMARY KEY);\n"
        second_sql = (
            "ALTER TABLE first ADD COLUMN label TEXT;\n"
            "CREATE TABLE second (first_id INTEGER REFERENCES first(id));\n"
        )
        self.write_migration("0001_first.py", first_sql)
        self.write_migration("0002_second.py", second_sql)
        connection = self.connect()
        self.assertEqual(
            self.migrations.apply_migrations(connection, self.migrations_dir),
            ["0001", "0002"],
        )
        columns = [row[1] for row in connection.execute("PRAGMA table_info(first)")]
        self.assertEqual(columns, ["id", "label"])
        rows = connection.execute(
            "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
        ).fetchall()
        self.assertEqual([row[0] for row in rows], ["0001", "0002"])
        self.assertEqual([row[1] for row in rows], ["0001_first", "0002_second"])
        self.assertEqual(rows[0][2], hashlib.sha256(first_sql.encode("utf-8")).hexdigest())
        self.assertEqual(rows[1][2], hashlib.sha256(second_sql.encode("utf-8")).hexdigest())
        self.assertTrue(all(row[3] for row in rows))
        self.assertEqual(
            self.migrations.apply_migrations(connection, self.migrations_dir), []
        )
        self.assertEqual(
            connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], 2
        )

    def test_duplicate_prefixes_and_bad_names_are_rejected(self):
        self.write_migration("0001_one.py", "CREATE TABLE one (id INTEGER);\n")
        self.write_migration("0001_two.py", "CREATE TABLE two (id INTEGER);\n")
        connection = self.connect()
        with self.assertRaises(self.migrations.MigrationError) as caught:
            self.migrations.apply_migrations(connection, self.migrations_dir)
        self.assertIn("duplicate", str(caught.exception).lower())

        (self.migrations_dir / "0001_two.py").unlink()
        (self.migrations_dir / "0001_one.py").unlink()
        self.write_migration("1_bad.py", "CREATE TABLE bad (id INTEGER);\n")
        with self.assertRaises(self.migrations.MigrationError):
            self.migrations.discover_migrations(self.migrations_dir)

    def test_failed_migration_rolls_back_statements_and_ledger_row(self):
        self.write_migration("0001_good.py", "CREATE TABLE good (id INTEGER);\n")
        self.write_migration(
            "0002_broken.py",
            "CREATE TABLE partial (id INTEGER);\n"
            "INSERT INTO missing_table (id) VALUES (1);\n",
        )
        connection = self.connect()
        with self.assertRaises(self.migrations.MigrationError):
            self.migrations.apply_migrations(connection, self.migrations_dir)
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertIn("good", tables)
        self.assertNotIn("partial", tables)
        self.assertEqual(
            [row[0] for row in connection.execute("SELECT version FROM schema_migrations")],
            ["0001"],
        )

        self.write_migration("0002_broken.py", "CREATE TABLE partial (id INTEGER);\n")
        self.assertEqual(
            self.migrations.apply_migrations(connection, self.migrations_dir), ["0002"]
        )
        self.assertIn(
            "partial",
            {
                row[0]
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            },
        )

    def test_applied_migration_content_is_immutable(self):
        self.write_migration("0001_initial.py", "CREATE TABLE thing (id INTEGER);\n")
        connection = self.connect()
        self.migrations.apply_migrations(connection, self.migrations_dir)
        self.write_migration("0001_initial.py", "CREATE TABLE thing (id INTEGER);\n-- edited\n")
        with self.assertRaises(self.migrations.MigrationError) as caught:
            self.migrations.apply_migrations(connection, self.migrations_dir)
        self.assertIn("checksum", str(caught.exception).lower())

    def test_database_with_an_unknown_migration_is_rejected(self):
        first = self.write_migration("0001_initial.py", "CREATE TABLE thing (id INTEGER);\n")
        self.write_migration("0002_extra.py", "CREATE TABLE extra (id INTEGER);\n")
        connection = self.connect()
        self.migrations.apply_migrations(connection, self.migrations_dir)
        (self.migrations_dir / "0002_extra.py").unlink()
        with self.assertRaises(self.migrations.MigrationError):
            self.migrations.apply_migrations(connection, self.migrations_dir)
        self.assertTrue(first.exists())

    def test_ledger_gap_is_rejected_before_reapplying(self):
        self.write_migration("0001_first.py", "CREATE TABLE first (id INTEGER);\n")
        self.write_migration("0002_second.py", "CREATE TABLE second (id INTEGER);\n")
        connection = self.connect()
        self.assertEqual(
            self.migrations.apply_migrations(connection, self.migrations_dir),
            ["0001", "0002"],
        )
        connection.execute("DELETE FROM schema_migrations WHERE version = '0001'")
        connection.execute("DROP TABLE first")
        connection.commit()
        with self.assertRaises(self.migrations.MigrationError) as caught:
            self.migrations.apply_migrations(connection, self.migrations_dir)
        self.assertIn("gap", str(caught.exception).lower())
        self.assertEqual(
            [row[0] for row in connection.execute("SELECT version FROM schema_migrations")],
            ["0002"],
        )
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertNotIn("first", tables)

    def test_concurrent_first_open_rechecks_ledger_after_waiting_for_lock(self):
        import threading

        self.write_migration("0001_initial.py", "CREATE TABLE works (id INTEGER);\n")
        connection = sqlite3.connect(self.tmp / "migrations.sqlite", check_same_thread=False)
        self.addCleanup(connection.close)
        ready = threading.Event()
        release = threading.Event()

        class PausedConnection:
            def __init__(self):
                self.paused = False

            @property
            def in_transaction(self):
                return connection.in_transaction

            def execute(self, sql, parameters=()):
                if sql == "BEGIN IMMEDIATE" and not self.paused:
                    self.paused = True
                    ready.set()
                    if not release.wait(10):
                        raise RuntimeError("test did not release the paused connection")
                return connection.execute(sql, parameters)

            def commit(self):
                return connection.commit()

            def rollback(self):
                return connection.rollback()

        wrapped = PausedConnection()
        outcome = {}

        def run_paused():
            try:
                outcome["applied"] = self.migrations.apply_migrations(
                    wrapped, self.migrations_dir
                )
            except BaseException as exc:  # noqa: BLE001 - re-raised on the test thread
                outcome["error"] = exc

        worker = threading.Thread(target=run_paused)
        worker.start()
        try:
            self.assertTrue(ready.wait(10), "connection never reached BEGIN IMMEDIATE")
            competitor = self.connect()
            self.assertEqual(
                self.migrations.apply_migrations(competitor, self.migrations_dir), ["0001"]
            )
            release.set()
            worker.join(10)
            self.assertFalse(worker.is_alive())
            if "error" in outcome:
                raise outcome["error"]
            self.assertEqual(outcome["applied"], [])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM works").fetchone()[0], 0)
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], 1
            )
        finally:
            release.set()
            worker.join(10)


class PackageMetadataTests(unittest.TestCase):
    def test_pyproject_declares_arle_for_python_311_without_runtime_dependencies(self):
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = data["project"]
        self.assertEqual(project["name"], "arle")
        self.assertEqual(project["requires-python"], ">=3.11")
        self.assertEqual(project.get("dependencies", []), [])
        self.assertEqual(project["scripts"]["arle"], "arle.cli:main")
        self.assertEqual(data["build-system"].get("requires"), [])

    def test_source_imports_only_the_standard_library(self):
        import_names = set(sys.stdlib_module_names)
        offenders = []
        for path in sorted((SRC / "arle").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    top = name.split(".")[0]
                    if top in import_names or top == "arle":
                        continue
                    offenders.append(f"{path.relative_to(ROOT)} imports {name}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()