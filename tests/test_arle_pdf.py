"""Tests for ARLE T11 PDF page parsing and evidence page locators.

Every PDF used here is generated at runtime under a temporary directory.  No
binary PDF, real paper data, network call or OCR/model call is used.  PyMuPDF
is optional: PDF-dependent classes skip with an install hint when it is absent,
while the explicit missing-dependency and packaging paths are tested separately.
"""
from __future__ import annotations

import hashlib
import io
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
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import pymupdf
except ImportError:  # pragma: no cover - the skip path is exercised without the extra
    pymupdf = None

from arle.errors import ArleError
from arle.parsers.pdf import ParsedPdf, page_warnings, parse_pdf

PDF_AVAILABLE = pymupdf is not None
PDF_SKIP_REASON = (
    "PyMuPDF is not installed; run: python -m pip install -e \".[pdf]\""
)

PAGE_WIDTH = 300
PAGE_HEIGHT = 400
FONT_SIZE = 12
TWO_PAGE_BLOCKS = [
    [("Alpha first page block.", (72.0, 72.0)), ("Beta second page block.", (72.0, 180.0))],
    [("Gamma second page block.", (50.0, 90.0))],
]


def _pdf_bytes(page_blocks) -> bytes:
    """Build a small synthetic PDF in memory: one page per item, no binary fixture."""
    document = pymupdf.open()
    try:
        for blocks in page_blocks:
            page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            for text, (x, y) in blocks or []:
                page.insert_text((x, y), text, fontsize=FONT_SIZE)
        return document.tobytes()
    finally:
        document.close()


def _search_rectangle(data: bytes, page_number: int, needle: str):
    """Return the rectangles PyMuPDF finds for needle; an independent bbox oracle."""
    document = pymupdf.open(stream=data, filetype="pdf")
    try:
        rects = document.load_page(page_number - 1).search_for(needle)
        if len(rects) != 1:
            raise AssertionError(f"expected one search rectangle for {needle!r}, got {rects}")
        return tuple(rects[0])
    finally:
        document.close()


@unittest.skipUnless(PDF_AVAILABLE, PDF_SKIP_REASON)
class PdfParserTests(unittest.TestCase):
    def test_two_page_blocks_use_one_based_page_block_and_source_bbox(self):
        data = _pdf_bytes(TWO_PAGE_BLOCKS)
        parsed = parse_pdf(data)

        self.assertIsInstance(parsed, ParsedPdf)
        self.assertEqual(parsed.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(parsed.page_count, 2)
        self.assertEqual(
            [(block.locator["page"], block.locator["block"]) for block in parsed.blocks],
            [(1, 1), (1, 2), (2, 1)],
        )
        self.assertEqual(
            [block.text for block in parsed.blocks],
            [
                "Alpha first page block.",
                "Beta second page block.",
                "Gamma second page block.",
            ],
        )
        self.assertTrue(all(block.section is None for block in parsed.blocks))
        self.assertEqual(
            [page.to_dict() for page in parsed.pages],
            [
                {"page": 1, "status": "extracted", "block_count": 2},
                {"page": 2, "status": "extracted", "block_count": 1},
            ],
        )

        for block in parsed.blocks:
            locator = block.locator
            self.assertEqual(locator["format"], "pdf")
            self.assertEqual(set(locator), {"format", "page", "block", "bbox"})
            bbox = locator["bbox"]
            self.assertEqual(len(bbox), 4)
            expected = _search_rectangle(
                data, locator["page"], block.text
            )
            for actual_part, expected_part in zip(bbox, expected):
                self.assertAlmostEqual(actual_part, expected_part, places=2)
            self.assertLess(bbox[0], bbox[2])
            self.assertLess(bbox[1], bbox[3])
            self.assertGreaterEqual(bbox[0], 0.0)
            self.assertGreaterEqual(bbox[1], 0.0)
            self.assertLessEqual(bbox[2], PAGE_WIDTH)
            self.assertLessEqual(bbox[3], PAGE_HEIGHT)

    def test_textless_page_is_ocr_required_and_keeps_other_page_blocks(self):
        data = _pdf_bytes(
            [
                [("Visible page one block.", (72.0, 72.0))],
                None,
                [("Visible page three block.", (72.0, 72.0))],
            ]
        )
        parsed = parse_pdf(data)

        self.assertEqual(
            [page.to_dict() for page in parsed.pages],
            [
                {"page": 1, "status": "extracted", "block_count": 1},
                {"page": 2, "status": "ocr_required", "block_count": 0},
                {"page": 3, "status": "extracted", "block_count": 1},
            ],
        )
        self.assertEqual([block.locator["page"] for block in parsed.blocks], [1, 3])
        self.assertEqual(
            page_warnings(parsed),
            [
                {
                    "code": "ocr_required",
                    "message": "Page 2 has no extractable text; OCR is required.",
                }
            ],
        )


WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")
DOCUMENT_VERSION_NAMESPACE = uuid.UUID("109ef5e6-4529-54eb-a685-5a0de867149b")
PASSAGE_NAMESPACE = uuid.UUID("9a2f3366-b1ae-53c4-9c0b-52bb137f10fa")
WORK_ALIAS = "arXiv:2401.11011"
WORK_TITLE = "Zeta PDF Study"


def _temporary_directory() -> Path:
    """Create a unique temporary directory for this test."""
    path = Path(tempfile.gettempdir()) / ("arle-t11-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


class PdfCliTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        fixture_path = self.tmp / "fixture.json"
        fixture_path.write_text(
            json.dumps(
                {"works": [{"title": WORK_TITLE, "year": 2024, "aliases": [WORK_ALIAS]}]}
            ),
            encoding="utf-8",
        )
        self.invoke_ok("seed-fixture", "--fixture", fixture_path)
        self.work_id = str(uuid.uuid5(WORK_ID_NAMESPACE, WORK_ALIAS.casefold()))
        self.pdf_bytes = _pdf_bytes(TWO_PAGE_BLOCKS)
        self.pdf_path = self.tmp / "paper.pdf"
        self.pdf_path.write_bytes(self.pdf_bytes)

    def write_document(self, name: str, data: bytes) -> Path:
        path = self.tmp / name
        path.write_bytes(data)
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
            proc.returncode,
            0,
            msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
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

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def expected_version(
        self, data: bytes | None = None, source_url=None, version_label=None, work_id=None
    ):
        data = self.pdf_bytes if data is None else data
        work_id = self.work_id if work_id is None else work_id
        digest = hashlib.sha256(data).hexdigest()
        version_id = str(
            uuid.uuid5(DOCUMENT_VERSION_NAMESPACE, f"{work_id}\npdf\n{digest}")
        )
        return {
            "version_id": version_id,
            "work_id": work_id,
            "sha256": digest,
            "source_url": source_url,
            "version_label": version_label,
        }

    def expected_passage_id(self, version_id: str, ordinal: int, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return str(
            uuid.uuid5(PASSAGE_NAMESPACE, f"{version_id}\n{ordinal}\n{digest}")
        )


@unittest.skipUnless(PDF_AVAILABLE, PDF_SKIP_REASON)
class PdfCliIngestTests(PdfCliTestBase):
    def test_ingest_pdf_stores_version_passages_and_retrievable_page_locators(self):
        source_url = "https://example.invalid/paper.pdf"
        result = self.invoke_ok(
            "ingest-pdf",
            "--work-id",
            self.work_id,
            "--input",
            self.pdf_path,
            "--source-url",
            source_url,
            "--version-label",
            "pdf-v1",
        )
        payload = result["data"]
        version = self.expected_version(
            source_url=source_url, version_label="pdf-v1"
        )

        self.assertEqual(result["warnings"], [])
        self.assertEqual(payload["version"], version)
        self.assertIs(payload["created"], True)
        self.assertEqual(payload["passage_count"], 3)
        self.assertEqual(payload["page_count"], 2)
        self.assertEqual(
            payload["pages"],
            [
                {"page": 1, "status": "extracted", "block_count": 2},
                {"page": 2, "status": "extracted", "block_count": 1},
            ],
        )
        texts = [
            "Alpha first page block.",
            "Beta second page block.",
            "Gamma second page block.",
        ]
        self.assertEqual(
            [item["content_sha256"] for item in payload["passages"]],
            [hashlib.sha256(text.encode("utf-8")).hexdigest() for text in texts],
        )
        for ordinal, item in enumerate(payload["passages"], start=1):
            self.assertEqual(item["version_id"], version["version_id"])
            self.assertEqual(item["ordinal"], ordinal)
            self.assertIsNone(item["section"])
            self.assertEqual(
                item["passage_id"],
                self.expected_passage_id(version["version_id"], ordinal, texts[ordinal - 1]),
            )
        self.assertEqual([item["locator"]["page"] for item in payload["passages"]], [1, 1, 2])
        self.assertEqual([item["locator"]["block"] for item in payload["passages"]], [1, 2, 1])
        self.assertEqual(
            self.query("SELECT kind, sha256 FROM document_versions"),
            [("pdf", version["sha256"])],
        )

        first = payload["passages"][0]
        detail = self.invoke_ok("get-passage", "--passage-id", first["passage_id"])["data"]
        self.assertEqual(detail["passage"]["text"], texts[0])
        self.assertEqual(detail["passage"]["locator"], first["locator"])
        self.assertEqual(detail["content_sha256"], first["content_sha256"])
        self.assertEqual(detail["version"], version)

        listing = self.invoke_ok(
            "list-passages", "--version-id", version["version_id"]
        )["data"]
        self.assertEqual(listing["version"], version)
        self.assertEqual(listing["passage_count"], 3)
        self.assertEqual(listing["passages"], payload["passages"])

    def test_reingesting_the_same_pdf_is_idempotent_and_reuses_all_ids(self):
        args = [
            "ingest-pdf",
            "--work-id",
            self.work_id,
            "--input",
            self.pdf_path,
        ]
        first = self.invoke_ok(*args)["data"]
        second = self.invoke_ok(*args)["data"]

        self.assertIs(first["created"], True)
        self.assertIs(second["created"], False)
        self.assertEqual(second["version"], first["version"])
        self.assertEqual(second["passages"], first["passages"])
        self.assertEqual(second["pages"], first["pages"])
        self.assertEqual(second["page_count"], first["page_count"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 3)

    def test_changed_pdf_creates_a_new_version_and_keeps_the_old_version_readable(self):
        first = self.invoke_ok(
            "ingest-pdf", "--work-id", self.work_id, "--input", self.pdf_path
        )["data"]
        changed_bytes = _pdf_bytes(
            TWO_PAGE_BLOCKS + [[("Delta third page block.", (72.0, 72.0))]]
        )
        self.pdf_path.write_bytes(changed_bytes)

        second = self.invoke_ok(
            "ingest-pdf", "--work-id", self.work_id, "--input", self.pdf_path
        )["data"]

        self.assertIs(second["created"], True)
        self.assertNotEqual(second["version"]["version_id"], first["version"]["version_id"])
        self.assertNotEqual(second["version"]["sha256"], first["version"]["sha256"])
        self.assertEqual(second["passage_count"], 4)
        self.assertEqual(second["page_count"], 3)
        self.assertEqual(second["pages"][2], {"page": 3, "status": "extracted", "block_count": 1})
        self.assertTrue(
            set(item["passage_id"] for item in first["passages"]).isdisjoint(
                item["passage_id"] for item in second["passages"]
            )
        )
        old_listing = self.invoke_ok(
            "list-passages", "--version-id", first["version"]["version_id"]
        )["data"]
        self.assertEqual(old_listing["passages"], first["passages"])
        old_detail = self.invoke_ok(
            "get-passage", "--passage-id", first["passages"][0]["passage_id"]
        )["data"]
        self.assertEqual(old_detail["passage"]["text"], "Alpha first page block.")
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 2)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 7)

    def test_mixed_textless_page_is_ocr_required_with_a_warning_and_no_passage(self):
        data = _pdf_bytes(
            [
                [("Visible page one block.", (72.0, 72.0))],
                None,
                [("Visible page three block.", (72.0, 72.0))],
            ]
        )
        path = self.write_document("mixed.pdf", data)
        result = self.invoke_ok(
            "ingest-pdf", "--work-id", self.work_id, "--input", path
        )
        payload = result["data"]

        self.assertEqual(payload["page_count"], 3)
        self.assertEqual(
            payload["pages"],
            [
                {"page": 1, "status": "extracted", "block_count": 1},
                {"page": 2, "status": "ocr_required", "block_count": 0},
                {"page": 3, "status": "extracted", "block_count": 1},
            ],
        )
        self.assertEqual(payload["passage_count"], 2)
        self.assertEqual([item["locator"]["page"] for item in payload["passages"]], [1, 3])
        self.assertEqual(
            result["warnings"],
            [
                {
                    "code": "ocr_required",
                    "message": "Page 2 has no extractable text; OCR is required.",
                }
            ],
        )

    def test_pdf_with_no_extractable_text_fails_ocr_required_and_writes_no_rows(self):
        path = self.write_document("scanned.pdf", _pdf_bytes([None, None]))
        payload = self.invoke_error(
            "ingest-pdf", "--work-id", self.work_id, "--input", path
        )

        self.assertEqual(payload["errors"][0]["code"], "ocr_required")
        self.assertIn("OCR", payload["errors"][0]["message"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 0)


def _encrypted_pdf_bytes() -> bytes:
    """Build a password-encrypted synthetic PDF in memory."""
    document = pymupdf.open()
    try:
        page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        page.insert_text((72.0, 72.0), "Encrypted synthetic page.", fontsize=FONT_SIZE)
        buffer = io.BytesIO()
        document.save(
            buffer,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-secret",
            user_pw="secret",
        )
        return buffer.getvalue()
    finally:
        document.close()


@unittest.skipUnless(PDF_AVAILABLE, PDF_SKIP_REASON)
class PdfFailureTests(PdfCliTestBase):
    def test_malformed_and_empty_pdf_fail_with_invalid_pdf_without_rows(self):
        for name, data in (
            ("malformed.pdf", b"this is not a real PDF"),
            ("empty.pdf", b""),
        ):
            with self.subTest(name=name):
                path = self.write_document(name, data)
                payload = self.invoke_error(
                    "ingest-pdf", "--work-id", self.work_id, "--input", path
                )
                self.assertEqual(payload["errors"][0]["code"], "invalid_pdf")
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 0)

    def test_encrypted_pdf_is_explicitly_inaccessible(self):
        path = self.write_document("encrypted.pdf", _encrypted_pdf_bytes())
        payload = self.invoke_error(
            "ingest-pdf", "--work-id", self.work_id, "--input", path
        )
        error = payload["errors"][0]
        self.assertEqual(error["code"], "pdf_encrypted")
        self.assertIn("encrypted", error["message"].lower())
        self.assertIn("inaccessible", error["message"].lower())
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)

    def test_page_limit_is_explicit_before_extraction(self):
        with self.assertRaises(ArleError) as caught:
            parse_pdf(self.pdf_bytes, max_pages=1)
        self.assertEqual(caught.exception.code, "pdf_page_limit_exceeded")
        self.assertIn("1-page limit", caught.exception.message)

    def test_pdf_input_over_25_mib_is_rejected_without_writing_rows(self):
        big = self.tmp / "big.pdf"
        with open(big, "wb") as handle:
            handle.truncate(25 * 1024 * 1024 + 1)
        payload = self.invoke_error(
            "ingest-pdf", "--work-id", self.work_id, "--input", big
        )
        self.assertEqual(payload["errors"][0]["code"], "input_too_large")
        self.assertIn("25 MiB", payload["errors"][0]["message"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)

    def test_missing_paths_directories_wrong_suffix_and_symlinks_are_rejected(self):
        args = lambda path: (
            "ingest-pdf",
            "--work-id",
            self.work_id,
            "--input",
            path,
        )
        self.assertEqual(
            self.invoke_error(*args(self.tmp / "missing.pdf"))["errors"][0]["code"],
            "input_not_found",
        )
        directory = self.tmp / "directory.pdf"
        directory.mkdir()
        self.assertEqual(
            self.invoke_error(*args(directory))["errors"][0]["code"],
            "input_directory",
        )
        wrong = self.write_document("paper.txt", b"not a pdf")
        self.assertEqual(
            self.invoke_error(*args(wrong))["errors"][0]["code"],
            "unsupported_input_type",
        )
        link = self.tmp / "link.pdf"
        try:
            os.symlink(self.pdf_path, link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"this platform cannot create symlinks here: {exc}")
        self.assertEqual(
            self.invoke_error(*args(link))["errors"][0]["code"], "input_symlink"
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)

    def test_unreadable_page_is_inaccessible_without_guessing_or_dropping_other_pages(self):
        class FakePage:
            def get_text(self, *args, **kwargs):
                return [(0.0, 0.0, 100.0, 20.0, "Recovered second page.\n", 0, 0)]

        class FakeDocument:
            needs_pass = False
            is_encrypted = False
            page_count = 2

            def load_page(self, index):
                if index == 0:
                    raise RuntimeError("cannot decode page one")
                return FakePage()

            def close(self):
                pass

        class FakePyMuPDF:
            @staticmethod
            def open(*args, **kwargs):
                return FakeDocument()

        with mock.patch("arle.parsers.pdf._load_pymupdf", return_value=FakePyMuPDF):
            parsed = parse_pdf(b"%PDF-synthetic-fake")
        self.assertEqual(
            [page.to_dict() for page in parsed.pages],
            [
                {"page": 1, "status": "inaccessible", "block_count": 0},
                {"page": 2, "status": "extracted", "block_count": 1},
            ],
        )
        self.assertEqual([block.text for block in parsed.blocks], ["Recovered second page."])
        self.assertEqual(parsed.blocks[0].locator["page"], 2)
        self.assertEqual(
            page_warnings(parsed),
            [
                {
                    "code": "pdf_page_inaccessible",
                    "message": "Page 1 could not be read; no text was extracted.",
                }
            ],
        )

    def test_uppercase_pdf_suffix_is_accepted(self):
        path = self.write_document("PAPER.PDF", self.pdf_bytes)
        payload = self.invoke_ok(
            "ingest-pdf", "--work-id", self.work_id, "--input", path
        )["data"]
        self.assertEqual(payload["version"], self.expected_version())


class PdfMissingDependencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pdf_path = self.tmp / "paper.pdf"
        self.pdf_path.write_bytes(b"%PDF-placeholder")

    def test_missing_pymupdf_raises_clear_error_with_the_optional_install_command(self):
        with mock.patch.dict(sys.modules, {"pymupdf": None}):
            with self.assertRaises(ArleError) as caught:
                parse_pdf(self.pdf_path.read_bytes())
        self.assertEqual(caught.exception.code, "pdf_dependency_missing")
        self.assertIn("PyMuPDF", caught.exception.message)
        self.assertIn("pip install -e", caught.exception.message)
        self.assertIn("[pdf]", caught.exception.message)

    def test_missing_pymupdf_is_a_json_envelope_failure(self):
        from arle.cli import main

        with mock.patch.dict(sys.modules, {"pymupdf": None}):
            output = io.StringIO()
            with redirect_stdout(output):
                status = main(
                    [
                        "ingest-pdf",
                        "--work-id",
                        "00000000-0000-0000-0000-000000000000",
                        "--input",
                        str(self.pdf_path),
                    ]
                )
        payload = json.loads(output.getvalue())
        self.assertEqual(status, 1)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["errors"][0]["code"], "pdf_dependency_missing")


class PdfPackagingTests(unittest.TestCase):
    def test_pyproject_declares_the_optional_pdf_extra_with_a_bounded_pymupdf_range(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]
        self.assertEqual(project.get("dependencies", []), [])
        # Top-level `pymupdf` exists only from 1.24.3; 1.24.0–1.24.2 shipped fitz only.
        self.assertEqual(
            project["optional-dependencies"]["pdf"], ["PyMuPDF>=1.24.3,<3"]
        )

    def test_build_backend_metadata_exposes_the_pdf_extra_and_requirement(self):
        from arle import build_backend

        directory = _temporary_directory()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        dist_info = build_backend.prepare_metadata_for_build_wheel(directory)
        metadata = (directory / dist_info / "METADATA").read_text(encoding="utf-8")
        lines = metadata.splitlines()
        self.assertIn("Provides-Extra: pdf", lines)
        self.assertIn(
            'Requires-Dist: PyMuPDF>=1.24.3,<3; extra == "pdf"', lines
        )


if __name__ == "__main__":
    unittest.main()
