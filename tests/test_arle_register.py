"""End-to-end T09 tests: generating idempotent Register change proposals.

Every repository mutation happens in a temporary copy of the tracked files; the
real 30-paper checkout is only ever read.  All fake candidate metadata is
synthetic and all SQLite files live under the system temporary directory.
"""
from __future__ import annotations

import hashlib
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
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")


def _temporary_directory() -> Path:
    """Create a temp directory without tempfile.mkdtemp's 0o700 mode.

    Some Windows sandboxes deny a restricted process access to a directory it
    has just created with mkdtemp.  os.mkdir with the default mode works there.
    """
    path = Path(tempfile.gettempdir()) / ("arle-t09-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _copy_repo(destination: Path) -> Path:
    """Copy only tracked files so local test debris never becomes an input."""
    listing = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True
    ).stdout.decode("utf-8")
    for relative in listing.split("\0"):
        if not relative:
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    return destination


def _tree_snapshot(repo: Path) -> dict[str, str]:
    return {
        path.relative_to(repo).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(repo.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(repo).parts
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


def _default_candidate() -> dict[str, object]:
    return {
        "title": "Synthetic Register Fixture",
        "year": 2031,
        "doi": "10.5555/arle.t09.fixture",
        "arxiv": "3101.00001",
        "openalex_id": "W9000000001",
        "authors": ["Ada Lovelace", "Grace Hopper"],
        "venue": "SyntheticConf",
        "version": "v2",
    }


class RegisterTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = _copy_repo(self.tmp / "repo")
        self.candidate = self.tmp / "candidate.json"
        self.db = self.tmp / "arle.sqlite"

    def write_candidate(self, payload) -> Path:
        self.candidate.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return self.candidate

    def write_default_candidate(self) -> Path:
        return self.write_candidate({"candidates": [_default_candidate()]})

    def run_arle(self, *args, db: Path | None = None):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC)
        env.pop("ARLE_DB", None)
        command = [sys.executable, "-m", "arle"]
        if db is not None:
            command.extend(["--db", str(db)])
        command.extend(str(arg) for arg in args)
        return subprocess.run(
            command,
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def register_args(self, *extra, family: str = "MA") -> tuple[object, ...]:
        return (
            "register",
            "--repo",
            str(self.repo),
            "--candidate",
            str(self.candidate),
            "--family",
            family,
            *extra,
        )

    def invoke_ok(self, *args, db: Path | None = None) -> dict:
        proc = self.run_arle(*args, db=db)
        self.assertEqual(
            proc.returncode,
            0,
            msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["warnings"], [])
        return payload

    def invoke_failed(self, *args, db: Path | None = None) -> dict:
        proc = self.run_arle(*args, db=db)
        self.assertNotEqual(proc.returncode, 0, msg=proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertIsNone(payload["data"])
        self.assertTrue(payload["errors"])
        self.assertEqual(payload["warnings"], [])
        for diagnostic in payload["errors"]:
            self.assertEqual(set(diagnostic), {"code", "message"})
            self.assertTrue(diagnostic["message"])
        return payload


class RegisterDryRunTests(RegisterTestCase):
    def test_dry_run_emits_a_validated_patch_without_writing(self):
        self.write_default_candidate()
        before = _tree_snapshot(self.repo)

        payload = self.invoke_ok(*self.register_args())

        data = payload["data"]
        self.assertEqual(data["mode"], "dry-run")
        self.assertIs(data["applied"], False)
        self.assertEqual(data["family"], "MA")
        self.assertEqual(len(data["revision"]), 64)
        self.assertEqual(data["validation"], "passed")
        self.assertEqual(len(data["registrations"]), 1)
        registration = data["registrations"][0]
        self.assertEqual(registration["paper_id"], "MA-005")
        self.assertEqual(registration["title"], "Synthetic Register Fixture")
        self.assertEqual(registration["year"], 2031)
        self.assertEqual(registration["citekey"], "arle-ma-005")
        self.assertEqual(registration["note_path"], "notes/multi-agent/arle-ma-005.md")
        self.assertEqual(
            registration["work_id"],
            str(uuid.uuid5(WORK_ID_NAMESPACE, "arxiv:3101.00001")),
        )
        self.assertEqual(
            registration["aliases"],
            [
                "arxiv:3101.00001",
                "doi:10.5555/arle.t09.fixture",
                "openalex:w9000000001",
            ],
        )
        self.assertEqual(data["already_registered"], [])
        self.assertEqual(data["inbox_updates"], [])
        self.assertEqual(
            data["changed_files"],
            [
                "notes/multi-agent/arle-ma-005.md",
                "papers.md",
                "references/library.bib",
                "references/paper-citekeys.json",
            ],
        )
        patch = data["patch"]
        self.assertIn("--- a/papers.md", patch)
        self.assertIn("+++ b/papers.md", patch)
        self.assertIn("+++ b/notes/multi-agent/arle-ma-005.md", patch)
        self.assertIn("+@misc{arle-ma-005,", patch)
        self.assertIn('"MA-005": "arle-ma-005"', patch)
        self.assertIn("+| MA-005 | 多 Agent | SyntheticConf 2031 | Synthetic Register Fixture |", patch)

        self.assertEqual(_tree_snapshot(self.repo), before)
        self.assertEqual(len(_tracker_rows(self.repo)), 30)
        self.assertNotIn("MA-005", (self.repo / "papers.md").read_text(encoding="utf-8"))
        self.assertFalse((self.repo / "notes/multi-agent/arle-ma-005.md").exists())


if __name__ == "__main__":
    unittest.main()
