"""Reader M0 (#86) fixture and EasyRead public-API contract tests.

These tests pin the generated F1/F2 PDF shape and the small, documented
EasyRead v1.5.4 surface the later Reader tickets may rely on.  They do not
claim the upstream product implements selection events or a public write API.
All PDFs and server state live in temporary directories and are never kept in Git.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

try:
    import pymupdf
except ImportError:  # pragma: no cover
    pymupdf = None

import reader_pdf_fixtures as fixtures

PDF_SKIP = "PyMuPDF is not installed; run: python -m pip install -e \".[pdf]\""
STUB_SHA = "a" * 64
STUB_PAPER_ID = "contract0001"
REPEATED = fixtures.REPEATED_SENTENCE

STUB_PAPER = {
    "schema": 2,
    "meta": {"title_en": "Contract Fixture Paper", "title_zh": "契约样例", "source_sha256": STUB_SHA,
             "page_count": 3, "pdf": "contract.pdf"},
    "translation": {"scope": "已译 3 / 3 页", "done_pages": [1, 2, 3], "note": ""},
    "glossary": [],
    "references": [{"id": "1", "text": "Synthetic reference for contract checking.", "page": 3}],
    "blocks": [
        {"id": "s2-1", "type": "para", "page": 2,
         "en": REPEATED + " " + REPEATED,
         "zh": "证据在两次阅读中都保持稳定。证据在两次阅读中都保持稳定。",
         "box": [0.1, 0.12, 0.45, 0.24]},
        {"id": "s2-2", "type": "para", "page": 2,
         "en": "A second paragraph has a distinct translation.", "zh": "第二段有另一份可区分的译文。"},
        {"id": "s3-1", "type": "para", "page": 3,
         "en": "Table 1 reports a synthetic accuracy value [1].",
         "zh": "表 1 报告了一个合成准确率值 [1]。"},
    ],
}

STUB_NOTES = {
    "n-sample-1": {"id": "n-sample-1", "anchor": "s2-1", "key": "s2-1", "quote": REPEATED,
                     "prefix": "", "suffix": " " + REPEATED, "kind": "note", "color": "yellow",
                     "body": "Synthetic note one.", "created": "2026-12-24T01:50:00Z",
                     "updated": "2026-12-24T01:50:00Z"},
    "n-sample-2": {"id": "n-sample-2", "anchor": "s2-1", "key": "s2-1", "quote": REPEATED,
                     "prefix": REPEATED + " ", "suffix": "", "kind": "question", "color": "blue",
                     "body": "Synthetic note two.", "created": "2026-12-24T01:50:01Z",
                     "updated": "2026-12-24T01:50:01Z"},
    "n-sample-3": {"id": "n-sample-3", "anchor": "s3-1", "key": "s3-1",
                     "quote": "Table 1 reports a synthetic accuracy value [1].",
                     "prefix": "", "suffix": "", "kind": "highlight", "color": "green",
                     "body": "Synthetic note three.", "created": "2026-12-24T01:50:02Z",
                     "updated": "2026-12-24T01:50:02Z"},
}
STUB_READER = {"schema": 2, "rev": 1, "edits": {}, "notes": STUB_NOTES,
               "paper_note": {}, "progress": {"ratio": 0.42}}


def locator_by_quote(block_text: str, note: dict):
    """Resolve a note quote to one character offset using its contextual fields."""
    quote = note["quote"]
    candidates = []
    pos = 0
    while True:
        pos = block_text.find(quote, pos)
        if pos < 0:
            break
        candidates.append(pos)
        pos += len(quote)
    contextual = []
    for pos in candidates:
        before = block_text[max(0, pos - len(note["prefix"])): pos]
        after = block_text[pos + len(quote): pos + len(quote) + len(note["suffix"])]
        if (not note["prefix"] or before == note["prefix"]) and (not note["suffix"] or after == note["suffix"]):
            contextual.append(pos)
    return candidates, contextual


class _ContractHandler(BaseHTTPRequestHandler):
    server_version = "EasyReadContractStub/1"

    def log_message(self, *args):
        pass

    def _json(self, code, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        server = self.server
        server.request_paths.append(self.path)
        if getattr(server, "delay", 0):
            time.sleep(server.delay)
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/version":
            self._json(200, {"api": server.api_version, "version": "1.5.4"})
            return
        if parsed.path == "/api/p/" + STUB_PAPER_ID + "/part/paper":
            self._json(200, {"data": server.state["paper"], "version": "contract-paper-1"})
            return
        if parsed.path == "/api/p/" + STUB_PAPER_ID + "/part/reader":
            self._json(200, {"data": server.state["reader"], "version": "contract-reader-1"})
            return
        if parsed.path == "/open":
            query = urllib.parse.parse_qs(parsed.query)
            if query.get("sha256", [""])[0] != STUB_SHA:
                self.send_response(302); self.send_header("Location", "/"); self.end_headers(); return
            block = query.get("block", [""])[0]
            location = "/read/" + STUB_PAPER_ID + (("#" + block) if block else "")
            self.send_response(302); self.send_header("Location", location); self.end_headers(); return
        self._json(404, {"error": "not found"})


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class _Stub:
    def __init__(self, state, api_version=1, delay=0.0):
        self.httpd = _QuietServer(("127.0.0.1", 0), _ContractHandler)
        self.httpd.state = state
        self.httpd.api_version = api_version
        self.httpd.delay = delay
        self.httpd.request_paths = []
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown(); self.httpd.server_close(); self.thread.join(timeout=5)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _get(url, *, timeout=2):
    request = urllib.request.Request(url)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        return error


@unittest.skipUnless(pymupdf is not None, PDF_SKIP)
class ReaderM0FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Plain mkdir avoids tempfile.mkdtemp()s chmod(0o700), which makes
        # directories unwritable inside this Windows sandbox.
        cls.out = Path(tempfile.gettempdir()) / ("reader-m0-fixtures-" + uuid4().hex)
        cls.out.mkdir()
        cls.manifest = fixtures.build_all(cls.out)
        cls.addClassCleanup(shutil.rmtree, cls.out, True)

    @classmethod
    def tearDownClass(cls):
        pass

    def test_R00_01_f1_six_page_shape(self):
        doc = pymupdf.open(self.out / "f1.pdf")
        self.addCleanup(doc.close)
        self.assertEqual(doc.page_count, 6)
        self.assertEqual([item[2] for item in doc.get_toc()], [1, 2, 3, 4, 5, 6])
        hits = doc[1].search_for(REPEATED)
        self.assertEqual(len(hits), 2)
        self.assertLess(hits[0].x0, hits[1].x0, "the two hits sit in the two columns")
        self.assertIn("exam-", doc[1].get_text())
        self.assertIn("ple crosses the line break", doc[1].get_text())
        self.assertEqual(len(doc[2].search_for(fixtures.TABLE1_CAPTION)), 1)
        self.assertIn("+13.3", doc[2].get_text())
        self.assertEqual(doc[3].rotation, 90)
        self.assertEqual(doc[4].get_text().strip(), "")
        self.assertGreaterEqual(len(doc[4].get_images()), 1)
        self.assertIn("Appendix A", doc[5].get_text())

    def test_R00_01_f2_is_100_pages_in_ten_groups(self):
        doc = pymupdf.open(self.out / "f2.pdf")
        self.addCleanup(doc.close)
        self.assertEqual(doc.page_count, 100)
        for index, page in enumerate(doc):
            slot = index % 10
            text = page.get_text()
            if slot < 6:
                self.assertIn("two-column text page", text.lower())
            elif slot < 8:
                self.assertIn("table page", text.lower())
            elif slot == 8:
                self.assertIn("formula and figure", text.lower())
            else:
                self.assertEqual(text.strip(), "")
        marker = "F2-G10-P09"
        self.assertIn(marker, doc[98].get_text())

    def test_R00_05_f1_variants_and_hashes(self):
        self.assertEqual(self.manifest["files"]["f1.pdf"]["pages"], 6)
        v2 = pymupdf.open(self.out / "f1_v2_inserted.pdf")
        self.addCleanup(v2.close)
        self.assertEqual(v2.page_count, 7)
        self.assertIn("V2 cover page", v2[0].get_text())
        v2_sha = hashlib.sha256((self.out / "f1_v2_inserted.pdf").read_bytes()).hexdigest()
        self.assertNotEqual(self.manifest["files"]["f1.pdf"]["sha256"], v2_sha)
        self.assertEqual(v2.get_toc()[0][2], 2, "bookmarks shift by one with the inserted cover")
        no_bookmarks = pymupdf.open(self.out / "f1_no_bookmarks.pdf")
        self.addCleanup(no_bookmarks.close)
        self.assertEqual(no_bookmarks.get_toc(), [])
        cross = pymupdf.open(self.out / "f1_cross_page.pdf")
        self.addCleanup(cross.close)
        self.assertIn("CROSS-PAGE", cross[1].get_text())
        self.assertIn("CROSS-PAGE", cross[2].get_text())
        encrypted = pymupdf.open(self.out / "f1_encrypted.pdf")
        self.addCleanup(encrypted.close)
        self.assertTrue(encrypted.needs_pass)
        with self.assertRaises(Exception):
            pymupdf.open(self.out / "f1_corrupt.pdf")


class ReaderM0EasyReadContractTests(unittest.TestCase):
    def test_R00_03_stub_reads_bilingual_blocks_and_three_notes(self):
        state = {"paper": STUB_PAPER, "reader": STUB_READER}
        with _Stub(state) as stub:
            version = json.loads(_get(stub.base + "/api/version").read())
            self.assertEqual(version, {"api": 1, "version": "1.5.4"})
            paper = json.loads(_get(stub.base + "/api/p/" + STUB_PAPER_ID + "/part/paper").read())
            reader = json.loads(_get(stub.base + "/api/p/" + STUB_PAPER_ID + "/part/reader").read())
            blocks = {b["id"]: b for b in paper["data"]["blocks"]}
            self.assertEqual(len(blocks), 3)
            self.assertEqual(blocks["s2-1"]["page"], 2)
            self.assertEqual(blocks["s2-1"]["en"], REPEATED + " " + REPEATED)
            self.assertIn("证据", blocks["s2-1"]["zh"])
            self.assertEqual(blocks["s2-1"]["box"], [0.1, 0.12, 0.45, 0.24])
            self.assertEqual(len(reader["data"]["notes"]), 3)
            n1 = reader["data"]["notes"]["n-sample-1"]
            n2 = reader["data"]["notes"]["n-sample-2"]
            candidates1, context1 = locator_by_quote(blocks["s2-1"]["en"], n1)
            candidates2, context2 = locator_by_quote(blocks["s2-1"]["en"], n2)
            self.assertEqual(candidates1, [0, len(REPEATED) + 1])
            self.assertEqual(context1, [0], "prefix/suffix disambiguates the first hit")
            self.assertEqual(context2, [len(REPEATED) + 1], "prefix/suffix disambiguates the second hit")
            response = _get(stub.base + "/open?sha256=" + STUB_SHA + "&block=s2-1")
            self.assertEqual(response.status, 302)
            self.assertEqual(response.headers["Location"], "/read/" + STUB_PAPER_ID + "#s2-1")
            self.assertFalse(any("/translate" in p or "/ops" in p for p in stub.httpd.request_paths))

    def test_R00_03_restart_keeps_state_and_offline_is_observable(self):
        state = {"paper": STUB_PAPER, "reader": STUB_READER}
        with _Stub(state) as stub:
            base = stub.base
            first = json.loads(_get(base + "/api/p/" + STUB_PAPER_ID + "/part/reader").read())
            self.assertEqual(first["data"]["rev"], 1)
        with self.assertRaises(Exception):
            _get(base + "/api/version", timeout=0.5)
        with _Stub(json.loads(json.dumps(state))) as stub2:
            again = json.loads(_get(stub2.base + "/api/p/" + STUB_PAPER_ID + "/part/reader").read())
            self.assertEqual(again["data"], first["data"])
            self.assertEqual(len(again["data"]["notes"]), 3)

    def test_R00_05_unknown_api_version_and_timeout_reject(self):
        with _Stub({"paper": STUB_PAPER, "reader": STUB_READER}, api_version=2) as stub:
            version = json.loads(_get(stub.base + "/api/version").read())
            self.assertNotEqual(version["api"], 1)
        with _Stub({"paper": STUB_PAPER, "reader": STUB_READER}, delay=0.5) as stub:
            t0 = time.monotonic()
            with self.assertRaises((TimeoutError, socket.timeout, urllib.error.URLError)):
                _get(stub.base + "/api/version", timeout=0.05)
            self.assertLess(time.monotonic() - t0, 0.45)

    def test_R00_05_deep_link_unknown_sha_goes_home_and_404_for_unknown_paper(self):
        with _Stub({"paper": STUB_PAPER, "reader": STUB_READER}) as stub:
            resp = _get(stub.base + "/open?sha256=" + "0" * 64)
            self.assertEqual(resp.status, 302)
            self.assertEqual(resp.headers["Location"], "/")
            missing = _get(stub.base + "/api/p/nope/part/paper")
            self.assertEqual(missing.status, 404)


if __name__ == "__main__":
    unittest.main()
