"""End-to-end tests for T10 local HTML/text ingest and traceable passages.

Every SQLite database and input document in this module lives in a temporary
directory.  All documents are synthetic and local; no test accesses the network
or the real repository data.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Frozen contract literals (see docs/arle-ingest.md).
WORK_ID_NAMESPACE = uuid.UUID("a6197933-0cfa-5bea-aaba-02aefc5296a4")
DOCUMENT_VERSION_NAMESPACE = uuid.UUID("109ef5e6-4529-54eb-a685-5a0de867149b")
PASSAGE_NAMESPACE = uuid.UUID("9a2f3366-b1ae-53c4-9c0b-52bb137f10fa")
WORK_ALIAS = "arXiv:2401.01010"
WORK_TITLE = "Zeta Ingest Study"

# Synthetic short HTML fixture.  Line numbers are used by locator assertions:
#   line 8  -> first <p>   (column 3, first character of the text)
#   line 11 -> second <p>  (column 3, first character of the text)
HTML_DOCUMENT = (
    "<!doctype html>\n"
    "<html>\n"
    "<head><title>Ignored head title</title>\n"
    "<style>p { color: red; }</style>\n"
    "<script>alert('head script')</script></head>\n"
    "<body>\n"
    "<h1>Zeta Study</h1>\n"
    "<p>First paragraph with <em>inline</em> markup &amp; entities.</p>\n"
    "<script>hidden_script()</script>\n"
    "<h2>Method</h2>\n"
    "<p>Second   paragraph\n"
    " spans lines.</p>\n"
    "<style>.hidden { display: none; }</style>\n"
    "</body>\n"
    "</html>\n"
)

FIRST_TEXT = "First paragraph with inline markup & entities."
SECOND_TEXT = "Second paragraph spans lines."

TEXT_DOCUMENT = (
    "\n"
    "First text paragraph\n"
    "continues here.\n"
    "\n"
    "\n"
    "Second text paragraph.\n"
)
TEXT_FIRST = "First text paragraph continues here."
TEXT_SECOND = "Second text paragraph."


def _temporary_directory() -> Path:
    """Create a temp directory without tempfile.mkdtemp's 0o700 mode."""
    path = Path(tempfile.gettempdir()) / ("arle-t10-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class IngestTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"
        self.fixture_path = self.tmp / "fixture.json"
        self.fixture_path.write_text(
            json.dumps(
                {"works": [{"title": WORK_TITLE, "year": 2024, "aliases": [WORK_ALIAS]}]}
            ),
            encoding="utf-8",
        )
        self.invoke_ok("seed-fixture", "--fixture", self.fixture_path)
        self.work_id = str(uuid.uuid5(WORK_ID_NAMESPACE, WORK_ALIAS.casefold()))

    # --- helpers ---------------------------------------------------------
    def write_document(self, name: str, text: str | bytes) -> Path:
        path = self.tmp / name
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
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

    def ingest_html(self, path=None, **options):
        document = path or self.write_document("paper.html", HTML_DOCUMENT)
        args = ["ingest", "--work-id", self.work_id, "--input", str(document)]
        for flag, value in options.items():
            args.extend(["--" + flag.replace("_", "-"), value])
        return self.invoke_ok(*args)

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def expected_version(
        self,
        data: bytes | str = HTML_DOCUMENT,
        kind: str = "html",
        source_url=None,
        version_label=None,
        work_id=None,
    ):
        work_id = self.work_id if work_id is None else work_id
        raw = data.encode("utf-8") if isinstance(data, str) else data
        digest = hashlib.sha256(raw).hexdigest()
        version_id = str(
            uuid.uuid5(
                DOCUMENT_VERSION_NAMESPACE, f"{work_id}\n{kind}\n{digest}"
            )
        )
        return {
            "version_id": version_id,
            "work_id": work_id,
            "sha256": digest,
            "source_url": source_url,
            "version_label": version_label,
        }

    def expected_passage_id(self, version_id: str, ordinal: int, text: str) -> str:
        return str(
            uuid.uuid5(
                PASSAGE_NAMESPACE,
                f"{version_id}\n{ordinal}\n{_sha256_text(text)}",
            )
        )

class HtmlIngestTests(IngestTestBase):
    # --- first tracer bullet: HTML ingest -> passage by ID ---------------
    def test_html_ingest_stores_version_and_get_passage_reads_it_by_id(self):
        result = self.ingest_html(
            source_url="https://example.invalid/paper.html",
            version_label="html-v1",
        )
        data = result["data"]
        version = self.expected_version(
            source_url="https://example.invalid/paper.html", version_label="html-v1"
        )
        self.assertEqual(data["version"], version)
        self.assertEqual(data["passage_count"], 2)
        self.assertIs(data["created"], True)
        version_id = version["version_id"]

        first_locator = {"format": "html", "line": 8, "column": 3}
        second_locator = {"format": "html", "line": 11, "column": 3}
        expected_summaries = [
            {
                "passage_id": self.expected_passage_id(version_id, 1, FIRST_TEXT),
                "version_id": version_id,
                "section": "Zeta Study",
                "ordinal": 1,
                "locator": first_locator,
                "content_sha256": _sha256_text(FIRST_TEXT),
            },
            {
                "passage_id": self.expected_passage_id(version_id, 2, SECOND_TEXT),
                "version_id": version_id,
                "section": "Method",
                "ordinal": 2,
                "locator": second_locator,
                "content_sha256": _sha256_text(SECOND_TEXT),
            },
        ]
        self.assertEqual(data["passages"], expected_summaries)
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM document_versions")[0][0], 1
        )
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 2)

        passage = self.invoke_ok(
            "get-passage", "--passage-id", expected_summaries[0]["passage_id"]
        )["data"]
        self.assertEqual(
            passage,
            {
                "passage": {
                    "passage_id": expected_summaries[0]["passage_id"],
                    "version_id": version_id,
                    "section": "Zeta Study",
                    "ordinal": 1,
                    "text": FIRST_TEXT,
                    "locator": first_locator,
                },
                "content_sha256": _sha256_text(FIRST_TEXT),
                "version": version,
            },
        )
        second = self.invoke_ok(
            "get-passage", "--passage-id", expected_summaries[1]["passage_id"]
        )["data"]["passage"]
        self.assertEqual(second["text"], SECOND_TEXT)
        self.assertEqual(second["section"], "Method")
        self.assertEqual(second["ordinal"], 2)
        # Hidden script/style/head text never becomes a passage.
        everything = json.dumps(result)
        for hidden in ("Ignored head title", "hidden_script", "head script", "display: none"):
            self.assertNotIn(hidden, everything)


class HtmlTextParserTests(unittest.TestCase):
    """Parser-level seams for the HTML/text extraction rules."""

    def test_html_headings_sections_and_block_extraction(self):
        from arle.parsers.html_text import parse_html

        html = (
            "<p>before</p>\n"
            "<h1>One</h1>\n"
            "<p>alpha</p>\n"
            "<h2>Two</h2>\n"
            "<div>beta <b>bold</b></div>\n"
            "<h3>Three</h3>\n"
            "<blockquote>gamma</blockquote>\n"
            "<p>delta<br>epsilon</p>\n"
            "<h4>   </h4>\n"
            "<ul><li>item one</li><li>item two</li></ul>\n"
            "<p>last</p>\n"
        )
        blocks = parse_html(html)
        self.assertEqual(
            [(block.section, block.text) for block in blocks],
            [
                (None, "before"),
                ("One", "alpha"),
                ("Two", "beta bold"),
                ("Three", "gamma"),
                ("Three", "delta epsilon"),
                ("Three", "item one"),
                ("Three", "item two"),
                ("Three", "last"),
            ],
        )
        self.assertEqual(
            [block.locator for block in blocks],
            [
                {"format": "html", "line": 1, "column": 3},
                {"format": "html", "line": 3, "column": 3},
                {"format": "html", "line": 5, "column": 5},
                {"format": "html", "line": 7, "column": 12},
                {"format": "html", "line": 8, "column": 3},
                {"format": "html", "line": 10, "column": 8},
                {"format": "html", "line": 10, "column": 25},
                {"format": "html", "line": 11, "column": 3},
            ],
        )

    def test_html_skips_script_style_head_template_and_comments(self):
        from arle.parsers.html_text import parse_html

        html = (
            "<head><title>Head Title</title><style>.a { color: red; }</style></head>\n"
            "<body>\n"
            "<p>keep</p>\n"
            "<SCRIPT>var x = '<p>fake in script</p>';</SCRIPT>\n"
            "<style>.b { display: none; }</style>\n"
            "<!-- <p>comment paragraph</p> -->\n"
            "<template><p>template paragraph</p></template>\n"
            "<p>kept   again</p>\n"
            "</body>\n"
        )
        blocks = parse_html(html)
        self.assertEqual(
            [(block.section, block.text) for block in blocks],
            [(None, "keep"), (None, "kept again")],
        )
        joined = " ".join(block.text for block in blocks)
        for hidden in ("Head Title", "fake in script", "color: red", "display: none", "comment paragraph", "template paragraph"):
            self.assertNotIn(hidden, joined)

    def test_omitted_head_close_is_tolerated_and_title_text_is_hidden(self):
        from arle.parsers.html_text import parse_html

        blocks = parse_html("<head><title>A Title</title><body><p>visible</p>")
        self.assertEqual([block.text for block in blocks], ["visible"])
        self.assertEqual([block.locator for block in blocks], [{"format": "html", "line": 1, "column": 37}])

    def test_html_entities_whitespace_empty_paragraphs_and_heading_only(self):
        from arle.parsers.html_text import parse_html

        blocks = parse_html(
            "<p>A&nbsp;B &amp; C&#33;</p>\n"
            "<p>   </p>\n"
            "<p>  lots\n of\t space  </p>\n"
        )
        self.assertEqual(
            [block.text for block in blocks], ["A B & C!", "lots of space"]
        )
        self.assertEqual(blocks[1].locator, {"format": "html", "line": 3, "column": 5})
        self.assertEqual(parse_html("<h1>Only a heading</h1>"), [])
        self.assertEqual(parse_html("   \n  "), [])

    def test_text_splits_blank_line_paragraphs_with_line_locators(self):
        from arle.parsers import ParsedBlock
        from arle.parsers.html_text import parse_text

        text = "\n  First   paragraph\n   continues  here.\n\n\nSecond paragraph.\n"
        blocks = parse_text(text)
        self.assertEqual(
            blocks,
            [
                ParsedBlock(
                    section=None,
                    text="First paragraph continues here.",
                    locator={"format": "text", "line": 2, "column": 2},
                ),
                ParsedBlock(
                    section=None,
                    text="Second paragraph.",
                    locator={"format": "text", "line": 6, "column": 0},
                ),
            ],
        )
        self.assertEqual(parse_text("\n\n \t\n"), [])
        self.assertEqual(
            parse_text("single line no newline"),
            [ParsedBlock(None, "single line no newline", {"format": "text", "line": 1, "column": 0})],
        )

    def test_parse_document_dispatches_only_on_an_explicit_kind(self):
        from arle.parsers.html_text import parse_document, parse_html, parse_text

        html = "<h1>S</h1><p>body</p>"
        self.assertEqual(parse_document(html, "html"), parse_html(html))
        self.assertEqual(parse_document("a\n\nb", "text"), parse_text("a\n\nb"))
        with self.assertRaises(ValueError):
            parse_document(html, "pdf")


class DocumentLifecycleTests(IngestTestBase):
    def test_text_ingest_and_list_passages_use_version_and_summary_shapes(self):
        path = self.write_document("notes.txt", TEXT_DOCUMENT)
        result = self.invoke_ok(
            "ingest", "--work-id", self.work_id, "--input", str(path)
        )["data"]
        version = self.expected_version(TEXT_DOCUMENT, kind="text")
        self.assertEqual(result["version"], version)
        self.assertEqual(result["passage_count"], 2)
        self.assertIs(result["created"], True)
        version_id = version["version_id"]
        summaries = [
            {
                "passage_id": self.expected_passage_id(version_id, 1, TEXT_FIRST),
                "version_id": version_id,
                "section": None,
                "ordinal": 1,
                "locator": {"format": "text", "line": 2, "column": 0},
                "content_sha256": _sha256_text(TEXT_FIRST),
            },
            {
                "passage_id": self.expected_passage_id(version_id, 2, TEXT_SECOND),
                "version_id": version_id,
                "section": None,
                "ordinal": 2,
                "locator": {"format": "text", "line": 6, "column": 0},
                "content_sha256": _sha256_text(TEXT_SECOND),
            },
        ]
        self.assertEqual(result["passages"], summaries)

        listing = self.invoke_ok("list-passages", "--version-id", version_id)["data"]
        self.assertEqual(
            listing,
            {"version": version, "passage_count": 2, "passages": summaries},
        )
        detail = self.invoke_ok(
            "get-passage", "--passage-id", summaries[1]["passage_id"]
        )["data"]
        self.assertEqual(detail["passage"]["text"], TEXT_SECOND)
        self.assertEqual(detail["passage"]["locator"], {"format": "text", "line": 6, "column": 0})
        self.assertEqual(detail["version"], version)

    def test_reingesting_the_same_file_reuses_the_same_ids_idempotently(self):
        first = self.ingest_html()["data"]
        again = self.ingest_html()["data"]
        self.assertIs(first["created"], True)
        self.assertIs(again["created"], False)
        self.assertEqual(again["version"], first["version"])
        self.assertEqual(again["passages"], first["passages"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 1)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 2)

        listing = self.invoke_ok(
            "list-passages", "--version-id", first["version"]["version_id"]
        )["data"]
        self.assertEqual(listing["passages"], first["passages"])

    def test_changed_content_creates_a_new_version_and_keeps_the_old_history(self):
        first = self.ingest_html()["data"]
        new_html = HTML_DOCUMENT.replace("<h2>Method</h2>", "<h2>Approach</h2>")
        new_path = self.write_document("paper-v2.html", new_html)
        new = self.ingest_html(path=new_path)["data"]

        self.assertIs(new["created"], True)
        self.assertEqual(new["version"], self.expected_version(new_html))
        self.assertNotEqual(new["version"]["version_id"], first["version"]["version_id"])
        self.assertNotEqual(new["version"]["sha256"], first["version"]["sha256"])
        old_ids = {item["passage_id"] for item in first["passages"]}
        new_ids = {item["passage_id"] for item in new["passages"]}
        self.assertTrue(old_ids.isdisjoint(new_ids))
        # The unchanged first paragraph keeps its content hash but is bound to
        # the new version, so its passage id must still change.
        self.assertEqual(
            new["passages"][0]["content_sha256"], first["passages"][0]["content_sha256"]
        )
        self.assertNotEqual(
            new["passages"][0]["passage_id"], first["passages"][0]["passage_id"]
        )
        self.assertEqual(new["passages"][1]["section"], "Approach")

        old_listing = self.invoke_ok(
            "list-passages", "--version-id", first["version"]["version_id"]
        )["data"]
        self.assertEqual(old_listing["passages"], first["passages"])
        old_passage = self.invoke_ok(
            "get-passage", "--passage-id", first["passages"][1]["passage_id"]
        )["data"]
        self.assertEqual(old_passage["passage"]["section"], "Method")
        self.assertEqual(old_passage["passage"]["text"], SECOND_TEXT)
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 2)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 4)

    def test_the_same_bytes_under_another_work_get_different_ids(self):
        path = self.write_document("paper.html", HTML_DOCUMENT)
        first = self.ingest_html(path=path)["data"]
        other_fixture = self.write_document(
            "other-fixture.json",
            json.dumps(
                {"works": [{"title": "Other Synthetic Work", "aliases": ["other:1"]}]}
            ),
        )
        self.invoke_ok("seed-fixture", "--fixture", other_fixture)
        other_work_id = str(uuid.uuid5(WORK_ID_NAMESPACE, "other:1"))
        other = self.invoke_ok(
            "ingest", "--work-id", other_work_id, "--input", str(path)
        )["data"]
        self.assertEqual(
            other["version"], self.expected_version(HTML_DOCUMENT, work_id=other_work_id)
        )
        self.assertNotEqual(other["version"]["version_id"], first["version"]["version_id"])
        self.assertTrue(
            {item["passage_id"] for item in other["passages"]}.isdisjoint(
                {item["passage_id"] for item in first["passages"]}
            )
        )

    def test_same_version_with_different_metadata_conflicts_without_changes(self):
        path = self.write_document("paper.html", HTML_DOCUMENT)
        base_args = [
            "ingest",
            "--work-id",
            self.work_id,
            "--input",
            str(path),
            "--source-url",
            "https://example.invalid/one",
            "--version-label",
            "v1",
        ]
        first = self.invoke_ok(*base_args)["data"]
        before_versions = self.query(
            "SELECT version_id, work_id, kind, sha256, source_url, version_label "
            "FROM document_versions"
        )
        before_passages = self.query(
            "SELECT passage_id, ordinal, text FROM passages ORDER BY ordinal"
        )

        variants = (
            ("source-url", "https://example.invalid/two"),
            ("version-label", "v2"),
            ("version-label", "   "),
            ("source-url", "   "),
        )
        expected_codes = (
            "ingest_conflict",
            "ingest_conflict",
            "invalid_version_label",
            "invalid_source_url",
        )
        for (option, value), expected_code in zip(variants, expected_codes):
            args = list(base_args)
            args[args.index("--" + option) + 1] = value
            with self.subTest(option=option, value=value):
                error = self.invoke_error(*args)
                self.assertEqual(error["errors"][0]["code"], expected_code)

        self.assertEqual(
            self.query(
                "SELECT version_id, work_id, kind, sha256, source_url, version_label "
                "FROM document_versions"
            ),
            before_versions,
        )
        self.assertEqual(
            self.query("SELECT passage_id, ordinal, text FROM passages ORDER BY ordinal"),
            before_passages,
        )
        listing = self.invoke_ok(
            "list-passages", "--version-id", first["version"]["version_id"]
        )["data"]
        self.assertEqual(listing["version"], first["version"])


class InputValidationTests(IngestTestBase):
    def ingest_args(self, path, work_id=None):
        return [
            "ingest",
            "--work-id",
            self.work_id if work_id is None else work_id,
            "--input",
            str(path),
        ]

    def test_missing_paths_directories_and_wrong_types_are_rejected(self):
        missing = self.tmp / "missing.html"
        self.assertEqual(
            self.invoke_error(*self.ingest_args(missing))["errors"][0]["code"],
            "input_not_found",
        )
        directory = self.tmp / "directory.html"
        directory.mkdir()
        self.assertEqual(
            self.invoke_error(*self.ingest_args(directory))["errors"][0]["code"],
            "input_directory",
        )
        for name in ("paper.pdf", "paper.md", "paper"):
            with self.subTest(name=name):
                wrong = self.write_document(name, HTML_DOCUMENT)
                self.assertEqual(
                    self.invoke_error(*self.ingest_args(wrong))["errors"][0]["code"],
                    "unsupported_input_type",
                )
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 0)

    def test_symlink_input_is_rejected(self):
        target = self.write_document("real.html", HTML_DOCUMENT)
        link = self.tmp / "link.html"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"this platform cannot create symlinks here: {exc}")
        payload = self.invoke_error(*self.ingest_args(link))
        self.assertEqual(payload["errors"][0]["code"], "input_symlink")
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)

    def test_empty_unreadable_encoding_and_textless_documents_are_rejected(self):
        cases = [
            ("zero bytes", b"", "empty_document"),
            ("whitespace only", b" \n\t", "empty_document"),
            ("invalid utf-8", b"<p>\xff\xfe</p>", "invalid_encoding"),
            ("nul bytes", b"<p>a\x00b</p>", "invalid_encoding"),
            ("script only", b"<script>alert(1)</script>", "empty_document"),
            ("heading only", b"<h1>Only a heading</h1>", "empty_document"),
            ("blank paragraph", b"<p>   </p>", "empty_document"),
            ("blank text", b"\n   \n", "empty_document"),
        ]
        for name, data, expected_code in cases:
            with self.subTest(case=name):
                path = self.write_document("case-" + uuid.uuid4().hex + ".html", data)
                payload = self.invoke_error(*self.ingest_args(path))
                self.assertEqual(
                    payload["errors"][0]["code"],
                    expected_code,
                    msg=payload["errors"][0]["message"],
                )
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)

    def test_input_over_25_mib_is_rejected(self):
        big = self.tmp / "big.html"
        with open(big, "wb") as handle:
            handle.truncate(25 * 1024 * 1024 + 1)
        payload = self.invoke_error(*self.ingest_args(big))
        self.assertEqual(payload["errors"][0]["code"], "input_too_large")
        self.assertIn("25 MiB", payload["errors"][0]["message"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)

    def test_extension_matching_is_case_insensitive(self):
        path = self.write_document("PAPER.HTML", HTML_DOCUMENT)
        result = self.invoke_ok(*self.ingest_args(path))["data"]
        self.assertEqual(result["version"], self.expected_version(HTML_DOCUMENT))

    def test_unknown_work_id_is_rejected_without_writing_document_rows(self):
        path = self.write_document("paper.html", HTML_DOCUMENT)
        missing_work = "00000000-0000-0000-0000-000000000000"
        payload = self.invoke_error(*self.ingest_args(path, work_id=missing_work))
        self.assertEqual(payload["errors"][0]["code"], "work_not_found")
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 0)

    def test_unknown_passage_and_version_ids_report_not_found(self):
        self.assertEqual(
            self.invoke_error("get-passage", "--passage-id", "no-such-passage")[
                "errors"
            ][0]["code"],
            "passage_not_found",
        )
        self.assertEqual(
            self.invoke_error("list-passages", "--version-id", "no-such-version")[
                "errors"
            ][0]["code"],
            "version_not_found",
        )
        for args in (("ingest",), ("get-passage",), ("list-passages",)):
            with self.subTest(args=args):
                self.assertEqual(
                    self.invoke_error(*args)["errors"][0]["code"], "usage_error"
                )

    def test_failed_passage_insert_rolls_back_the_version_and_earlier_passages(self):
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
        path = self.write_document("paper.html", HTML_DOCUMENT)
        payload = self.invoke_error(*self.ingest_args(path))
        self.assertEqual(payload["errors"][0]["code"], "database_error")
        self.assertIn("injected passage failure", payload["errors"][0]["message"])
        self.assertEqual(self.query("SELECT COUNT(*) FROM document_versions")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM passages")[0][0], 0)

        connection = sqlite3.connect(self.db)
        try:
            connection.execute("DROP TRIGGER fail_second_passage")
            connection.commit()
        finally:
            connection.close()
        retried = self.invoke_ok(*self.ingest_args(path))["data"]
        self.assertIs(retried["created"], True)
        self.assertEqual(retried["passage_count"], 2)


class MigrationUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = _temporary_directory()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = self.tmp / "arle.sqlite"

    def test_a_t06_database_is_upgraded_with_migration_0010(self):
        import sqlite3 as sqlite

        from arle.db import open_database
        from arle.migrations import apply_migrations, discover_migrations

        old_dir = self.tmp / "old-migrations"
        old_dir.mkdir()
        shutil.copyfile(
            ROOT / "src" / "arle" / "migrations" / "0001_initial.py",
            old_dir / "0001_initial.py",
        )
        connection = sqlite.connect(self.db)
        try:
            self.assertEqual(apply_migrations(connection, old_dir), ["0001"])
        finally:
            connection.close()

        versions = [item.version for item in discover_migrations()]
        # T12 appends 0011_passage_search; T07 appends 0020_repo_import; T18 appends 0022_research; T22 appends 0023_runs.
        self.assertEqual(versions, ["0001", "0010", "0011", "0020", "0021", "0022", "0023"])
        self.assertEqual(
            [item.name for item in discover_migrations()],
            [
                "0001_initial",
                "0010_passages",
                "0011_passage_search",
                "0020_repo_import",
                "0021_claim_verification",
                "0022_research",
                "0023_runs",
            ],
        )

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
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue({"works", "work_aliases", "document_versions", "passages"} <= tables)
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_list(passages)").fetchall()[0][2],
                "document_versions",
            )
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
