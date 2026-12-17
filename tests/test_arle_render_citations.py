"""End-to-end T17 tests: stable citekey and BibTeX / CSL-JSON citation export.

Every SQLite database lives in a unique system temporary directory.  The real
repository is only read (and its library.bib hash is checked before and after).
Synthetic external works are seeded through the normal T06 CLI.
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

from arle.repo_import import parse_bibtex  # noqa: E402

_DEFAULT_DB = object()


def _temporary_directory() -> Path:
    path = Path(tempfile.gettempdir()) / ("arle-t17-test-" + uuid.uuid4().hex)
    path.mkdir()
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RenderCitationsTestCase(unittest.TestCase):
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

    def invoke_payload(self, *args, db=_DEFAULT_DB):
        proc = self.run_arle(*args, db=db)
        self.assertEqual(
            proc.returncode, 0, msg="stderr:\n" + proc.stderr + "\nstdout:\n" + proc.stdout
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(set(payload), {"schema_version", "data", "warnings", "errors"})
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["errors"], [])
        return proc, payload

    def invoke_ok(self, *args, db=_DEFAULT_DB):
        _, payload = self.invoke_payload(*args, db=db)
        return payload

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def import_real_repo(self):
        payload = self.invoke_ok("import-repo", "--repo", ROOT)
        self.assertTrue(payload["data"]["applied"])
        return payload

    def seed_external(self, *works):
        fixture = self.tmp / ("fixture-" + uuid.uuid4().hex + ".json")
        fixture.write_text(
            json.dumps({"schema_version": "1.0", "works": list(works)}),
            encoding="utf-8",
        )
        return self.invoke_ok("seed-fixture", "--fixture", fixture)

    def render(self, work_ids, style):
        args = ["render-citations"]
        for work_id in work_ids:
            args.extend(["--work-id", work_id])
        args.extend(["--style", style])
        return self.invoke_payload(*args)


class RegisteredBibtexExportTests(RenderCitationsTestCase):
    def test_real_import_renders_30_original_citekeys_and_bibtex(self):
        mapping = json.loads(
            (ROOT / "references" / "paper-citekeys.json").read_text(encoding="utf-8")
        )
        library = ROOT / "references" / "library.bib"
        entries = {entry.key: entry.text for entry in parse_bibtex(library.read_text(encoding="utf-8"))}
        before = _sha256(library)
        self.import_real_repo()
        rows = self.query(
            "SELECT w.work_id, w.repo_paper_id, c.citekey, c.bibtex FROM works w "
            "JOIN work_citations c ON c.work_id = w.work_id"
        )
        self.assertEqual(len(rows), 30)
        self.assertEqual({row[2] for row in rows}, set(mapping.values()))

        proc, payload = self.render([row[0] for row in rows], "bibtex")
        data = payload["data"]
        self.assertEqual(data["style"], "bibtex")
        self.assertEqual(data["total"], 30)
        citations = data["citations"]
        self.assertEqual(len(citations), 30)
        self.assertEqual([item["citekey"] for item in citations], sorted(mapping.values()))
        for item in citations:
            self.assertEqual(item["origin"], "registered")
            self.assertEqual(item["bibtex"], entries[item["citekey"]])
        self.assertEqual(data["bibtex"], "\n\n".join(item["bibtex"] for item in citations))
        self.assertEqual(payload["warnings"], [])

        repeated = self.run_arle(
            "render-citations",
            *[part for row in rows for part in ("--work-id", row[0])],
            "--style",
            "bibtex",
        )
        self.assertEqual(repeated.stdout, proc.stdout)
        self.assertEqual(_sha256(library), before)


class RegisteredCslJsonExportTests(RenderCitationsTestCase):
    def test_real_import_csl_json_is_valid_parseable_and_keeps_all_30_citekeys(self):
        mapping = json.loads(
            (ROOT / "references" / "paper-citekeys.json").read_text(encoding="utf-8")
        )
        self.import_real_repo()
        rows = self.query(
            "SELECT w.work_id, c.citekey FROM works w "
            "JOIN work_citations c ON c.work_id = w.work_id"
        )
        proc, payload = self.render([row[0] for row in rows], "csl-json")
        data = payload["data"]
        self.assertEqual(data["style"], "csl-json")
        self.assertEqual(data["total"], 30)
        citations = data["citations"]
        csl = data["csl"]
        self.assertEqual(len(citations), 30)
        self.assertEqual(len(csl), 30)
        self.assertEqual([item["csl"] for item in citations], csl)
        self.assertEqual(sorted(item["id"] for item in csl), sorted(mapping.values()))
        for citation in citations:
            self.assertEqual(citation["origin"], "registered")
            self.assertEqual(citation["citekey"], citation["csl"]["id"])
        self.assertEqual(payload["warnings"], [])
        for item in csl:
            self.assertIsInstance(item["id"], str)
            self.assertIsInstance(item["type"], str)
            self.assertTrue(item["title"])
            self.assertIsInstance(item["author"], list)
            self.assertTrue(item["author"])
            for name in item["author"]:
                self.assertTrue("literal" in name or ("family" in name and "given" in name))
            date_parts = item["issued"]["date-parts"][0]
            self.assertTrue(date_parts and isinstance(date_parts[0], int))

        by_id = {item["id"]: item for item in csl}
        cemri = by_id["cemri2025mast"]
        self.assertEqual(cemri["type"], "article-journal")
        self.assertEqual(cemri["title"], "Why Do Multi-Agent LLM Systems Fail?")
        self.assertEqual(cemri["author"][0], {"family": "Cemri", "given": "Mert"})
        self.assertEqual(len(cemri["author"]), 13)
        self.assertEqual(cemri["issued"], {"date-parts": [[2025]]})
        self.assertEqual(cemri["URL"], "https://arxiv.org/abs/2503.13657")
        self.assertEqual(cemri["container-title"], "arXiv preprint arXiv:2503.13657")

        multi = by_id["zhu-etal-2025-multiagentbench"]
        self.assertEqual(multi["type"], "paper-conference")
        self.assertEqual(
            multi["title"],
            "MultiAgentBench: Evaluating the Collaboration and Competition of LLM Agents",
        )
        self.assertEqual(multi["DOI"], "10.18653/v1/2025.acl-long.421")
        self.assertEqual(multi["page"], "8580-8622")
        self.assertTrue(multi["container-title"].startswith("Proceedings of the 63rd Annual Meeting"))
        self.assertEqual(multi["author"][0], {"family": "Zhu", "given": "Kunlun"})

        repeated = self.run_arle(
            "render-citations",
            *[part for row in rows for part in ("--work-id", row[0])],
            "--style",
            "csl-json",
        )
        self.assertEqual(repeated.stdout, proc.stdout)


class ExternalWorkExportTests(RenderCitationsTestCase):
    def seed_versioned_external(self, year=2024):
        work = {
            "title": "Synthetic External Work",
            "aliases": [
                "arXiv:2401.99999v2",
                "arXiv:2401.99999v1",
                "doi:10.1000/synthetic.external",
                "https://example.invalid/external-work",
            ],
        }
        if year is not None:
            work["year"] = year
        self.seed_external(work)
        return self.query("SELECT work_id FROM works")[0][0]

    def test_external_bibtex_uses_hash_citekey_omits_missing_author_and_warns(self):
        work_id = self.seed_versioned_external()
        expected_key = "ext-" + hashlib.sha256(work_id.encode("utf-8")).hexdigest()[:16]

        proc, payload = self.render([work_id], "bibtex")
        data = payload["data"]
        self.assertEqual(data["total"], 1)
        citation = data["citations"][0]
        self.assertEqual(citation["origin"], "external")
        self.assertEqual(citation["citekey"], expected_key)
        entry = parse_bibtex(citation["bibtex"])[0]
        self.assertEqual(entry.key, expected_key)
        self.assertEqual(entry.entry_type, "misc")
        self.assertEqual(entry.fields["title"], "Synthetic External Work")
        self.assertEqual(entry.fields["year"], "2024")
        self.assertNotIn("author", entry.fields)
        self.assertEqual(entry.fields["eprint"], "2401.99999v1")
        self.assertEqual(entry.fields["archiveprefix"], "arXiv")
        self.assertEqual(entry.fields["doi"], "10.1000/synthetic.external")
        self.assertEqual(entry.fields["url"], "https://example.invalid/external-work")
        self.assertNotIn("journal", entry.fields)
        self.assertEqual([warning["code"] for warning in payload["warnings"]], ["citation_metadata_missing"])
        self.assertIn("author", payload["warnings"][0]["message"])
        self.assertIn(work_id, payload["warnings"][0]["message"])

        repeated = self.run_arle(
            "render-citations", "--work-id", work_id, "--style", "bibtex"
        )
        self.assertEqual(repeated.stdout, proc.stdout)

    def test_external_csl_json_omits_author_and_year_without_inventing_values(self):
        work_id = self.seed_versioned_external(year=None)
        _, payload = self.render([work_id], "csl-json")
        self.assertEqual(payload["data"]["total"], 1)
        item = payload["data"]["csl"][0]
        self.assertEqual(item["id"], payload["data"]["citations"][0]["citekey"])
        self.assertEqual(item["type"], "document")
        self.assertEqual(item["title"], "Synthetic External Work")
        self.assertEqual(item["DOI"], "10.1000/synthetic.external")
        self.assertEqual(item["URL"], "https://example.invalid/external-work")
        self.assertNotIn("author", item)
        self.assertNotIn("issued", item)
        self.assertNotIn("container-title", item)
        codes_and_text = [(w["code"], w["message"]) for w in payload["warnings"]]
        self.assertEqual(len(codes_and_text), 2)
        self.assertTrue(all(code == "citation_metadata_missing" for code, _ in codes_and_text))
        self.assertIn("author", codes_and_text[0][1])
        self.assertIn("year", codes_and_text[1][1])

    def test_version_aliases_resolve_and_dedupe_to_one_work(self):
        work_id = self.seed_versioned_external()
        aliases = [
            "arXiv:2401.99999v1",
            "arxiv:2401.99999v2",
            "DOI:10.1000/Synthetic.External",
            work_id,
            "arxiv:2401.99999v2",
        ]
        _, payload = self.render(aliases, "bibtex")
        self.assertEqual(payload["data"]["total"], 1)
        self.assertEqual(len(payload["data"]["citations"]), 1)
        self.assertEqual(payload["data"]["citations"][0]["work_id"], work_id)
        self.assertEqual(len(payload["warnings"]), 1)

    def test_unknown_work_is_a_clear_failure_even_when_other_works_exist(self):
        work_id = self.seed_versioned_external()
        proc = self.run_arle(
            "render-citations",
            "--work-id",
            work_id,
            "--work-id",
            "no-such-work",
            "--style",
            "bibtex",
        )
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertIsNone(payload["data"])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual([error["code"] for error in payload["errors"]], ["work_not_found"])
        self.assertIn("no-such-work", payload["errors"][0]["message"])


class SourceLinkTests(RenderCitationsTestCase):
    def test_registered_source_link_falls_back_to_bibtex_url_without_inventing_version(self):
        self.import_real_repo()
        work_id = self.query("SELECT work_id FROM works WHERE repo_paper_id = ?", ("MA-001",))[0][0]
        _, payload = self.render([work_id], "csl-json")
        citation = payload["data"]["citations"][0]
        self.assertEqual(
            citation["source_links"],
            [
                {
                    "url": "https://arxiv.org/abs/2503.13657",
                    "version": None,
                    "version_id": None,
                    "kind": None,
                    "markdown": "[https://arxiv.org/abs/2503.13657](https://arxiv.org/abs/2503.13657)",
                }
            ],
        )

    def test_ingested_source_links_include_each_version_and_markdown_label(self):
        self.seed_external(
            {
                "title": "Versioned External Work",
                "year": 2025,
                "aliases": ["arxiv:2401.88888"],
            }
        )
        work_id = self.query("SELECT work_id FROM works")[0][0]
        ingested = {}
        for label in ("v2", "v1"):
            source = self.tmp / ("paper-" + label + ".html")
            source.write_text(
                "<html><body><p>Unique paragraph for " + label + ".</p></body></html>",
                encoding="utf-8",
            )
            url = "https://example.invalid/versioned-work-" + label
            result = self.invoke_ok(
                "ingest",
                "--work-id", work_id,
                "--input", source,
                "--source-url", url,
                "--version-label", label,
            )
            ingested[label] = (result["data"]["version"]["version_id"], url)
        before = _sha256(self.db)
        _, payload = self.render([work_id], "csl-json")
        links = payload["data"]["citations"][0]["source_links"]
        self.assertEqual([link["version"] for link in links], ["v1", "v2"])
        self.assertEqual(
            [(link["version_id"], link["url"]) for link in links],
            [ingested[label] for label in ("v1", "v2")],
        )
        for link in links:
            self.assertEqual(link["kind"], "html")
            self.assertIn(link["url"], link["markdown"])
            self.assertIn(link["version"], link["markdown"])
            self.assertTrue(link["markdown"].startswith("["))
        self.assertEqual(_sha256(self.db), before)


class OrderingAndUsageTests(RenderCitationsTestCase):
    def test_mixed_works_are_sorted_by_citekey_deduplicated_and_read_only(self):
        self.import_real_repo()
        self.seed_external(
            {"title": "Another External Work", "aliases": ["arxiv:2401.77777"], "year": 2023}
        )
        ma001 = self.query("SELECT work_id FROM works WHERE repo_paper_id = ?", ("MA-001",))[0][0]
        external = self.query(
            "SELECT work_id FROM works WHERE repo_paper_id IS NULL"
        )[0][0]
        before = _sha256(self.db)
        _, first = self.render([external, ma001, external], "bibtex")
        _, reversed_order = self.render([ma001, external], "bibtex")
        self.assertEqual(first, reversed_order)
        citations = first["data"]["citations"]
        self.assertEqual(first["data"]["total"], 2)
        self.assertEqual(len(citations), 2)
        self.assertEqual([c["citekey"] for c in citations], sorted(c["citekey"] for c in citations))
        self.assertEqual({c["origin"] for c in citations}, {"registered", "external"})
        self.assertEqual(_sha256(self.db), before)

    def test_bad_arguments_and_unconfigured_database_use_the_t06_error_envelope(self):
        proc = self.run_arle("render-citations", "--work-id", "x", "--style", "xml")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["errors"][0]["code"], "usage_error")
        self.assertIsNone(payload["data"])

        proc = self.run_arle("render-citations", "--style", "bibtex")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["errors"][0]["code"], "usage_error")

        proc = self.run_arle(
            "render-citations", "--work-id", "x", "--style", "bibtex", db=None
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["errors"][0]["code"], "database_not_configured")

    def test_blank_reference_is_reported_as_unknown_work(self):
        proc = self.run_arle("render-citations", "--work-id", "   ", "--style", "bibtex")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["errors"][0]["code"], "work_not_found")
        self.assertEqual(payload["data"], None)


class BibtexSafetyTests(RenderCitationsTestCase):
    def _work_id_for_title(self, title):
        rows = self.query("SELECT work_id FROM works WHERE title = ?", (title,))
        self.assertEqual(len(rows), 1)
        return rows[0][0]

    def test_backslash_and_brace_titles_emit_parseable_bibtex(self):
        titles = [
            "Ends with backslash \\",
            r"Double \\{brace}",
            "Only } closing brace",
            "Only { opening brace",
            r"Mixed \{ and \} and \\",
            "Percent 100% & hash # underscore _ dollar $ tilde ~ caret ^",
            "Injection } close, note = {pwned",
        ]
        for index, title in enumerate(titles):
            with self.subTest(title=title):
                self.seed_external(
                    {
                        "title": title,
                        "year": 2024,
                        "aliases": [f"arxiv:2401.{70000 + index}"],
                    }
                )
                work_id = self._work_id_for_title(title)
                _, payload = self.render([work_id], "bibtex")
                citation = payload["data"]["citations"][0]
                parsed = parse_bibtex(citation["bibtex"])
                self.assertEqual(len(parsed), 1)
                entry = parsed[0]
                self.assertEqual(entry.key, citation["citekey"])
                self.assertEqual(
                    set(entry.fields), {"title", "year", "eprint", "archiveprefix", "url"}
                )
                self.assertTrue(entry.fields["title"])
                self.assertNotIn("note", entry.fields)
                self.assertNotIn("injected", " ".join(entry.fields.values()))

    def test_alias_derived_fields_cannot_inject_bibtex_fields(self):
        attacks = [
            ("doi", "doi:10.1/x}, note = {injected"),
            ("url", "https://example.invalid/x}, note = {injected"),
            ("eprint", "arxiv:2401.99999v1}, note = {injected"),
        ]
        for index, (field, alias) in enumerate(attacks):
            with self.subTest(field=field):
                title = "Alias injection probe " + str(index)
                self.seed_external({"title": title, "year": 2024, "aliases": [alias]})
                work_id = self._work_id_for_title(title)
                _, payload = self.render([work_id], "bibtex")
                entry = parse_bibtex(payload["data"]["citations"][0]["bibtex"])[0]
                self.assertEqual(set(entry.fields), {"title", "year"})
                self.assertNotIn("note", entry.fields)
                self.assertNotIn("injected", " ".join(entry.fields.values()))
                self.assertIn(
                    "citation_metadata_invalid",
                    [warning["code"] for warning in payload["warnings"]],
                )

                _, csl_payload = self.render([work_id], "csl-json")
                csl_item = csl_payload["data"]["csl"][0]
                self.assertEqual(set(csl_item), {"id", "type", "title", "issued"})

    def test_markdown_source_link_neutralizes_newlines_and_html(self):
        self.seed_external(
            {"title": "Markdown safety", "year": 2025, "aliases": ["arxiv:2401.88888"]}
        )
        work_id = self._work_id_for_title("Markdown safety")
        source = self.tmp / "markdown-safety.html"
        source.write_text(
            "<html><body><p>Markdown safety paragraph.</p></body></html>",
            encoding="utf-8",
        )
        label = "v1\n[click](javascript:alert(1)) <script>alert(1)</script>"
        self.invoke_ok(
            "ingest",
            "--work-id", work_id,
            "--input", source,
            "--source-url", "https://example.invalid/markdown-safety.html",
            "--version-label", label,
        )
        _, payload = self.render([work_id], "csl-json")
        link = payload["data"]["citations"][0]["source_links"][0]
        markdown = link["markdown"]
        self.assertEqual(link["version"], label)
        self.assertNotIn("\n", markdown)
        self.assertNotIn("<script>", markdown)
        self.assertIn("&lt;script&gt;", markdown)
        self.assertIn("\\[click\\]", markdown)
        self.assertNotIn("[click](", markdown)


if __name__ == "__main__":
    unittest.main()
