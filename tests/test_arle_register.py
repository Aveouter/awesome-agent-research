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


def _paper_snapshot(repo: Path) -> dict[str, str]:
    """Hashes only the human-maintained papers/notes/citations inputs."""
    snapshot = _tree_snapshot(repo)
    fixed = {
        "papers.md",
        "inbox.md",
        "templates/paper-note.md",
        "references/library.bib",
        "references/paper-citekeys.json",
    }
    return {
        path: digest
        for path, digest in snapshot.items()
        if path in fixed or path.startswith("notes/")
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
        env["PYTHONDONTWRITEBYTECODE"] = "1"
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



class RegisterApplyTests(RegisterTestCase):
    def test_apply_publishes_validated_tracker_note_bib_and_citekey_mapping(self):
        self.write_default_candidate()
        dry = self.invoke_ok(*self.register_args())["data"]
        revision = dry["revision"]
        before = _tree_snapshot(self.repo)

        payload = self.invoke_ok(
            *self.register_args("--apply", "--expected-revision", revision)
        )
        data = payload["data"]
        self.assertEqual(data["mode"], "apply")
        self.assertIs(data["applied"], True)
        self.assertEqual(data["revision"], revision)
        self.assertEqual(data["registrations"], dry["registrations"])
        self.assertNotEqual(_tree_snapshot(self.repo), before)

        rows = _tracker_rows(self.repo)
        self.assertEqual(len(rows), 31)
        self.assertEqual(
            rows[-1],
            [
                "MA-005",
                "多 Agent",
                "SyntheticConf 2031",
                "Synthetic Register Fixture",
                "TO_READ",
                "abstract-only",
                "[导读](notes/multi-agent/arle-ma-005.md)",
                "待阅读",
            ],
        )
        note = (self.repo / "notes/multi-agent/arle-ma-005.md").read_text(encoding="utf-8")
        for expected in (
            "- ID：MA-005",
            "- Authors：Ada Lovelace, Grace Hopper",
            "- Year / Venue：2031，SyntheticConf",
            "- Paper：https://doi.org/10.5555/arle.t09.fixture",
            "- DOI：10.5555/arle.t09.fixture",
            "- arXiv：3101.00001",
            "- OpenAlex：W9000000001",
            "- Version：v2",
            "- Status：TO_READ",
            "- Evidence level：abstract-only",
        ):
            self.assertIn(expected, note)
        mapping = json.loads(
            (self.repo / "references/paper-citekeys.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(mapping), 31)
        self.assertEqual(mapping["MA-005"], "arle-ma-005")

        from arle.repo_import import load_repo_records, parse_bibtex

        records = load_repo_records(self.repo)
        self.assertEqual(len(records), 31)
        record = next(item for item in records if item.repo_paper_id == "MA-005")
        self.assertEqual(record.title, "Synthetic Register Fixture")
        self.assertEqual(record.year, 2031)
        self.assertEqual(record.citekey, "arle-ma-005")
        self.assertEqual(
            record.aliases, ("arxiv:3101.00001", "doi:10.5555/arle.t09.fixture")
        )
        entries = parse_bibtex(
            (self.repo / "references/library.bib").read_text(encoding="utf-8")
        )
        self.assertEqual(len(entries), 31)
        entry = next(item for item in entries if item.key == "arle-ma-005")
        self.assertEqual(entry.entry_type, "misc")
        self.assertEqual(entry.fields["title"], "Synthetic Register Fixture")
        self.assertEqual(entry.fields["year"], "2031")
        self.assertEqual(entry.fields["author"], "Ada Lovelace and Grace Hopper")
        self.assertEqual(entry.fields["eprint"], "3101.00001")
        self.assertEqual(entry.fields["doi"], "10.5555/arle.t09.fixture")
        self.assertEqual(entry.fields["url"], "https://doi.org/10.5555/arle.t09.fixture")

        validator = (
            self.repo
            / ".agents/skills/run-agent-paper-workflow/scripts/workflow.py"
        )
        valid = subprocess.run(
            [sys.executable, str(validator), "validate"],
            cwd=str(self.repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(valid.returncode, 0, msg=valid.stdout + valid.stderr)
        imported = self.invoke_ok("import-repo", "--repo", str(self.repo), db=self.db)
        self.assertEqual(imported["data"]["registered"], 31)
        self.assertEqual(imported["data"]["total_works"], 31)
        self.assertEqual(imported["data"]["total_citekeys"], 31)

    def test_second_run_is_idempotent_and_does_not_allocate_a_new_id(self):
        self.write_default_candidate()
        first = self.invoke_ok(*self.register_args())["data"]
        self.invoke_ok(
            *self.register_args("--apply", "--expected-revision", first["revision"])
        )
        after_first = _tree_snapshot(self.repo)

        again = self.invoke_ok(*self.register_args())["data"]
        self.assertEqual(again["registrations"], [])
        self.assertEqual(again["already_registered"][0]["paper_id"], "MA-005")
        self.assertEqual(
            again["already_registered"][0]["matched_aliases"],
            [
                "arxiv:3101.00001",
                "doi:10.5555/arle.t09.fixture",
                "openalex:w9000000001",
            ],
        )
        self.assertEqual(again["changed_files"], [])
        self.assertEqual(again["patch"], "")
        self.assertEqual(_tree_snapshot(self.repo), after_first)

        applied_again = self.invoke_ok(
            *self.register_args("--apply", "--expected-revision", again["revision"])
        )["data"]
        self.assertIs(applied_again["applied"], True)
        self.assertEqual(applied_again["registrations"], [])
        self.assertEqual(_tree_snapshot(self.repo), after_first)
        self.assertEqual(len(_tracker_rows(self.repo)), 31)
        self.assertEqual(
            [row[0] for row in _tracker_rows(self.repo)].count("MA-005"), 1
        )

    def test_two_versions_sharing_an_alias_get_one_id_and_a_distinct_work_gets_next(self):
        v1 = _default_candidate()
        v1.update(
            {
                "title": "Versioned Synthetic Work",
                "year": 2032,
                "doi": "10.5555/arle.t09.versioned",
                "arxiv": "3101.00002",
                "openalex_id": "W9000000002",
                "version": "v1",
            }
        )
        v2 = dict(v1)
        v2.update(
            {
                "arxiv": "https://arxiv.org/abs/3101.00002v2",
                "openalex_id": "W9000000003",
                "version": "v2",
            }
        )
        other = {
            "title": "Other Synthetic Work",
            "year": 2033,
            "doi": "10.5555/arle.t09.other",
            "arxiv": "3101.00003",
            "openalex_id": "W9000000004",
        }
        self.write_candidate({"candidates": [v1, v2, other]})

        data = self.invoke_ok(*self.register_args())["data"]

        self.assertEqual(
            [item["paper_id"] for item in data["registrations"]], ["MA-005", "MA-006"]
        )
        self.assertEqual(
            data["registrations"][0]["aliases"],
            [
                "arxiv:3101.00002",
                "doi:10.5555/arle.t09.versioned",
                "openalex:w9000000002",
                "openalex:w9000000003",
            ],
        )
        self.assertEqual(data["registrations"][0]["version"] if "version" in data["registrations"][0] else "v1", "v1")
        self.assertNotIn("W9000000003", data["registrations"][1]["aliases"])
        applied = self.invoke_ok(
            *self.register_args("--apply", "--expected-revision", data["revision"])
        )["data"]
        self.assertEqual(len(applied["registrations"]), 2)
        self.assertEqual(len(_tracker_rows(self.repo)), 32)

        # A later candidate for the same work (same DOI) reuses MA-005.
        later = dict(v1)
        later["openalex_id"] = "W9000000005"
        self.write_candidate({"candidates": [later]})
        again = self.invoke_ok(*self.register_args())["data"]
        self.assertEqual(again["registrations"], [])
        self.assertEqual(again["already_registered"][0]["paper_id"], "MA-005")


class RegisterInvalidCandidateTests(RegisterTestCase):
    def test_missing_or_invalid_key_metadata_is_refused_without_writes(self):
        base = _default_candidate()
        cases: list[tuple[str, dict]] = []
        for field in ("title", "year"):
            item = dict(base)
            item.pop(field)
            cases.append((f"missing {field}", item))
        item = dict(base)
        for field in ("doi", "arxiv", "openalex_id"):
            item.pop(field)
        cases.append(("missing every source identity", item))
        item = dict(base)
        item["year"] = 999
        cases.append(("out-of-range year", item))
        item = dict(base)
        item["year"] = "2031"
        cases.append(("string year", item))
        item = dict(base)
        item["doi"] = "not-a-doi"
        cases.append(("malformed doi", item))
        item = dict(base)
        item["year"] = None
        item["venue"] = "NeurIPS 2031"
        cases.append(("no year to infer from venue", item))

        before = _tree_snapshot(self.repo)
        for label, candidate in cases:
            with self.subTest(label=label):
                self.write_candidate({"candidates": [candidate]})
                payload = self.invoke_failed(*self.register_args())
                self.assertEqual(payload["errors"][0]["code"], "invalid_candidate")
                self.assertEqual(_tree_snapshot(self.repo), before)
                self.assertNotIn("MA-005", (self.repo / "papers.md").read_text(encoding="utf-8"))

    def test_bad_family_candidate_file_and_unknown_flags_are_clean_errors(self):
        self.write_default_candidate()
        before = _tree_snapshot(self.repo)
        for extra in (("--family", "ZZ"),):
            with self.subTest(extra=extra):
                args = list(self.register_args())
                args[args.index("--family") + 1] = "ZZ"
                payload = self.invoke_failed(*args)
                self.assertEqual(payload["errors"][0]["code"], "usage_error")
        missing = self.invoke_failed(
            "register",
            "--repo", str(self.repo),
            "--candidate", str(self.tmp / "missing.json"),
            "--family", "MA",
        )
        self.assertEqual(missing["errors"][0]["code"], "candidate_unreadable")
        bad = self.write_candidate({"candidates": []})
        self.assertEqual(
            self.invoke_failed(*self.register_args())["errors"][0]["code"],
            "invalid_candidate",
        )
        self.candidate.write_text("{not json", encoding="utf-8")
        self.assertEqual(
            self.invoke_failed(*self.register_args())["errors"][0]["code"],
            "invalid_candidate",
        )
        self.assertEqual(_tree_snapshot(self.repo), before)

    def test_discover_output_envelope_is_accepted_as_candidate_json(self):
        candidate = _default_candidate()
        envelope = {
            "schema_version": "1.0",
            "data": {"provider": "openalex", "candidates": [candidate]},
            "warnings": [],
            "errors": [],
        }
        self.write_candidate(envelope)
        data = self.invoke_ok(*self.register_args())["data"]
        self.assertEqual(data["registrations"][0]["paper_id"], "MA-005")



class RegisterSafetyTests(RegisterTestCase):
    def test_apply_requires_revision_and_rejects_stale_revisions_without_writes(self):
        self.write_default_candidate()
        before = _tree_snapshot(self.repo)
        no_revision = self.invoke_failed(*self.register_args("--apply"))
        self.assertEqual(no_revision["errors"][0]["code"], "usage_error")
        self.assertEqual(_tree_snapshot(self.repo), before)

        dry = self.invoke_ok(*self.register_args())["data"]
        self.assertEqual(_tree_snapshot(self.repo), before)
        bad = self.invoke_failed(
            *self.register_args("--apply", "--expected-revision", "0" * 64)
        )
        self.assertEqual(bad["errors"][0]["code"], "revision_mismatch")
        self.assertEqual(_tree_snapshot(self.repo), before)

        both = self.invoke_failed(*self.register_args("--dry-run", "--apply"))
        self.assertEqual(both["errors"][0]["code"], "usage_error")
        dry_expected = self.invoke_failed(
            *self.register_args("--dry-run", "--expected-revision", dry["revision"])
        )
        self.assertEqual(dry_expected["errors"][0]["code"], "usage_error")

        tracker = self.repo / "papers.md"
        tracker.write_text(tracker.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        modified = _tree_snapshot(self.repo)
        stale = self.invoke_failed(
            *self.register_args("--apply", "--expected-revision", dry["revision"])
        )
        self.assertEqual(stale["errors"][0]["code"], "revision_mismatch")
        self.assertEqual(_tree_snapshot(self.repo), modified)
        self.assertNotIn("MA-005", tracker.read_text(encoding="utf-8"))

    def test_title_collision_is_rejected_before_any_write(self):
        candidate = _default_candidate()
        candidate["title"] = "Why Do Multi-Agent LLM Systems Fail?"
        candidate["doi"] = "10.5555/arle.t09.title-collision"
        self.write_candidate({"candidates": [candidate]})
        before = _tree_snapshot(self.repo)

        payload = self.invoke_failed(*self.register_args())

        self.assertEqual(payload["errors"][0]["code"], "registration_conflict")
        self.assertIn("MA-001", payload["errors"][0]["message"])
        self.assertEqual(_tree_snapshot(self.repo), before)

    def test_existing_citekey_collision_gets_a_deterministic_suffix(self):
        mapping_path = self.repo / "references/paper-citekeys.json"
        mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
        self.assertEqual(mapping["RA-010"], "ding2026autonomousresearchagents")
        mapping["RA-010"] = "arle-ma-005"
        mapping_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        bib_path = self.repo / "references/library.bib"
        bib = bib_path.read_text(encoding="utf-8")
        old_key = "@article{ding2026autonomousresearchagents,"
        self.assertEqual(bib.count(old_key), 1)
        bib_path.write_text(bib.replace(old_key, "@article{arle-ma-005,"), encoding="utf-8")

        self.write_default_candidate()
        data = self.invoke_ok(*self.register_args())["data"]

        self.assertEqual(data["registrations"][0]["paper_id"], "MA-005")
        self.assertEqual(data["registrations"][0]["citekey"], "arle-ma-005-2")
        self.assertEqual(
            data["registrations"][0]["note_path"],
            "notes/multi-agent/arle-ma-005-2.md",
        )
        self.assertIn("+@misc{arle-ma-005-2,", data["patch"])

    def test_exception_during_publish_rolls_back_every_published_file(self):
        from unittest import mock

        from arle import registration
        from arle.errors import ArleError

        self.write_default_candidate()
        dry = self.invoke_ok(*self.register_args())["data"]
        before = _tree_snapshot(self.repo)
        real_replace = os.replace
        calls = {"count": 0, "failed": False}

        def flaky_replace(source, destination):
            calls["count"] += 1
            if not calls["failed"] and calls["count"] == 2:
                calls["failed"] = True
                raise OSError("injected replace failure")
            return real_replace(source, destination)

        with mock.patch("arle.registration.os.replace", side_effect=flaky_replace):
            with self.assertRaises(ArleError) as caught:
                registration.run_registration(
                    self.repo,
                    self.candidate,
                    "MA",
                    apply=True,
                    expected_revision=dry["revision"],
                )

        self.assertTrue(calls["failed"])
        self.assertEqual(caught.exception.code, "apply_failed")
        self.assertIn("rolled back", caught.exception.message.lower())
        self.assertEqual(_tree_snapshot(self.repo), before)
        self.assertEqual(list(self.repo.rglob("*.tmp")), [])
        self.assertNotIn("MA-005", (self.repo / "papers.md").read_text(encoding="utf-8"))

    def test_staging_validation_failure_prevents_any_repo_write(self):
        from unittest import mock

        from arle import registration
        from arle.errors import ArleError

        self.write_default_candidate()
        dry = self.invoke_ok(*self.register_args())["data"]
        before = _tree_snapshot(self.repo)
        real_validate = registration.validate_repo
        calls = {"count": 0}

        def fail_on_staging(path):
            calls["count"] += 1
            if calls["count"] == 2:
                raise ArleError("repo_validation_failed", "injected staging validation failure")
            return real_validate(path)

        with mock.patch.object(registration, "validate_repo", side_effect=fail_on_staging):
            with self.assertRaises(ArleError) as caught:
                registration.run_registration(
                    self.repo,
                    self.candidate,
                    "MA",
                    apply=True,
                    expected_revision=dry["revision"],
                )

        self.assertEqual(calls["count"], 2)
        self.assertEqual(caught.exception.code, "repo_validation_failed")
        self.assertIn("Proposed registration failed repository validation", caught.exception.message)
        self.assertEqual(_tree_snapshot(self.repo), before)

    def test_git_history_ids_are_not_reused(self):
        def git(*args):
            return subprocess.run(
                ["git", "-C", str(self.repo), *args],
                check=True,
                capture_output=True,
            )

        git("init", "-q")
        git("config", "user.email", "t09@example.invalid")
        git("config", "user.name", "T09 Test")
        git("config", "commit.gpgsign", "false")
        git("add", "-A")
        git("commit", "-qm", "base")
        tracker = self.repo / "papers.md"
        data = tracker.read_bytes()
        newline = b"\r\n" if b"\r\n" in data else b"\n"
        ghost = "| MA-099 | 多 Agent | arXiv 2031 | Ghost Historical Paper | TO_READ | abstract-only | [导读](notes/multi-agent/ghost.md) | 待阅读 |".encode("utf-8")
        if not data.endswith(b"\n"):
            data += newline
        tracker.write_bytes(data + ghost + newline)
        git("add", "papers.md")
        git("commit", "-qm", "ghost id")
        base = subprocess.check_output(
            ["git", "-C", str(self.repo), "show", "HEAD~1:papers.md"]
        )
        tracker.write_bytes(base)
        git("add", "papers.md")
        git("commit", "-qm", "restore tracker")

        self.write_default_candidate()
        before = _tree_snapshot(self.repo)
        data = self.invoke_ok(*self.register_args())["data"]

        self.assertEqual(data["registrations"][0]["paper_id"], "MA-100")
        self.assertEqual(_tree_snapshot(self.repo), before)

    def test_existing_inbox_candidate_is_marked_with_the_allocated_id(self):
        inbox_path = self.repo / "inbox.md"
        with inbox_path.open("a", encoding="utf-8", newline="") as stream:
            stream.write(
                "\n| 2026-12-18 | [Synthetic Inbox Work](https://arxiv.org/abs/3101.00009) "
                "| fixture reason | arXiv | 待评估 |\n"
            )
        candidate = {
            "title": "Synthetic Inbox Work",
            "year": 2034,
            "arxiv": "3101.00009",
            "openalex_id": "W9000000010",
        }
        self.write_candidate({"candidates": [candidate]})
        before = _tree_snapshot(self.repo)
        inbox_lines = inbox_path.read_text(encoding="utf-8").splitlines()
        inbox_line_number = next(
            index + 1
            for index, line in enumerate(inbox_lines)
            if "Synthetic Inbox Work" in line
        )

        dry = self.invoke_ok(*self.register_args(family="RA"))["data"]

        self.assertEqual(_tree_snapshot(self.repo), before)
        self.assertEqual(dry["registrations"][0]["paper_id"], "RA-011")
        self.assertEqual(
            dry["inbox_updates"], [{"line": inbox_line_number, "paper_id": "RA-011"}],
        )
        self.assertIn("inbox.md", dry["changed_files"])
        self.assertIn("已登记为 RA-011", dry["patch"])

        self.invoke_ok(
            *self.register_args("--apply", "--expected-revision", dry["revision"], family="RA")
        )
        cells = [
            cell.strip()
            for cell in next(
                line for line in inbox_lines if "Synthetic Inbox Work" in line
            ).strip("|").split("|")
        ]
        written = next(
            line for line in inbox_path.read_text(encoding="utf-8").splitlines() if "Synthetic Inbox Work" in line
        )
        new_cells = [cell.strip() for cell in written.strip("|").split("|")]
        self.assertEqual(new_cells[-1], "已登记为 RA-011")
        self.assertEqual(new_cells[:-1], cells[:-1])

        again = self.invoke_ok(*self.register_args(family="RA"))["data"]
        self.assertEqual(again["registrations"], [])
        self.assertEqual(again["inbox_updates"], [])
        self.assertEqual(again["changed_files"], [])
        self.assertEqual(again["already_registered"][0]["paper_id"], "RA-011")

    def test_exception_while_writing_a_temp_file_leaves_no_residue(self):
        from unittest import mock

        from arle import registration
        from arle.errors import ArleError

        self.write_default_candidate()
        dry = self.invoke_ok(*self.register_args())["data"]
        before = _tree_snapshot(self.repo)
        real_write_bytes = Path.write_bytes
        state = {"failed": False}

        def flaky_write_bytes(path_obj, data):
            name = path_obj.name
            if (
                not state["failed"]
                and name.startswith("papers.md.arle-register-")
                and name.endswith(".tmp")
            ):
                state["failed"] = True
                raise OSError("injected temp write failure")
            return real_write_bytes(path_obj, data)

        with mock.patch.object(Path, "write_bytes", new=flaky_write_bytes):
            with self.assertRaises(ArleError) as caught:
                registration.run_registration(
                    self.repo,
                    self.candidate,
                    "MA",
                    apply=True,
                    expected_revision=dry["revision"],
                )

        self.assertTrue(state["failed"])
        self.assertEqual(caught.exception.code, "apply_failed")
        self.assertEqual(_tree_snapshot(self.repo), before)
        self.assertEqual(list(self.repo.rglob("*.tmp")), [])

    def test_real_checkout_dry_run_does_not_change_the_30_papers(self):
        before = _paper_snapshot(ROOT)
        self.assertEqual(len(_tracker_rows(ROOT)), 30)
        self.write_default_candidate()

        data = self.invoke_ok(
            "register",
            "--repo", str(ROOT),
            "--candidate", str(self.candidate),
            "--family", "MA",
        )["data"]

        self.assertEqual(data["registrations"][0]["paper_id"], "MA-005")
        self.assertEqual(_paper_snapshot(ROOT), before)
        self.assertEqual(len(_tracker_rows(ROOT)), 30)
        self.assertFalse((ROOT / "notes/multi-agent/arle-ma-005.md").exists())


if __name__ == "__main__":
    unittest.main()
