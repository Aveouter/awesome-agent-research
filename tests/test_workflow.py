from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / ".agents/skills/run-agent-paper-workflow/scripts/workflow.py"
)
SPEC = importlib.util.spec_from_file_location("research_workflow", SCRIPT)
assert SPEC and SPEC.loader
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)


class WorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "notes").mkdir()
        (self.root / "artifacts").mkdir()
        self.tracker = self.root / "papers.md"
        self.tracker.write_text(
            "# Paper Tracker\n\n"
            "| ID | 方向 | 年份/会议 | 论文 | 状态 | Evidence | 笔记 | 下一步 |\n"
            "|---|---|---|---|---|---|---|---|\n"
            "| MA-001 | 多 Agent | 2025 | Example | TO_READ | skimmed | "
            "[导读](notes/example.md) | 精读 |\n",
            encoding="utf-8",
        )
        self.note = self.root / "notes/example.md"
        self.note.write_text(
            "# Example\n\n"
            "- ID：MA-001\n"
            "- Paper：https://example.com/paper\n"
            "- Status：TO_READ（AI 导读已建，本人待精读）\n"
            "- Evidence level：skimmed\n",
            encoding="utf-8",
        )
        (self.root / "references").mkdir()
        self.mapping_path = self.root / "references/paper-citekeys.json"
        self.bibliography_path = self.root / "references/library.bib"
        self.write_citekeys({"MA-001": "example2025paper"})
        self.bibliography_path.write_text(
            "@article{example2025paper,\n"
            "  title = {Example},\n"
            "  year = {2025}\n"
            "}\n",
            encoding="utf-8",
        )
        self.root_patch = mock.patch.object(workflow, "ROOT", self.root)
        self.tracker_patch = mock.patch.object(workflow, "TRACKER", self.tracker)
        self.root_patch.start()
        self.tracker_patch.start()

    def tearDown(self) -> None:
        self.tracker_patch.stop()
        self.root_patch.stop()
        self.temp_dir.cleanup()

    def test_transition_replaces_the_complete_status_value(self) -> None:
        with mock.patch.object(workflow, "validate", return_value=[]):
            result = workflow.transition("MA-001", "SKIMMED", None)

        self.assertEqual(result, 0)
        self.assertIn("- Status：SKIMMED\n", self.note.read_text(encoding="utf-8"))
        self.assertNotIn("本人待精读", self.note.read_text(encoding="utf-8"))

    def test_transition_rejects_a_reason_that_can_break_the_table(self) -> None:
        original_tracker = self.tracker.read_text(encoding="utf-8")
        original_note = self.note.read_text(encoding="utf-8")

        with mock.patch.object(workflow, "validate", return_value=[]):
            result = workflow.transition("MA-001", "ARCHIVED", "证据不足 | 暂停")

        self.assertEqual(result, 1)
        self.assertEqual(self.tracker.read_text(encoding="utf-8"), original_tracker)
        self.assertEqual(self.note.read_text(encoding="utf-8"), original_note)

    def test_validate_rejects_an_artifact_for_an_untracked_paper(self) -> None:
        (self.root / "artifacts/MA-999").mkdir()

        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            errors = workflow.validate()

        self.assertIn(
            "artifacts/MA-999: paper ID is absent from papers.md",
            errors,
        )

    def check(self):
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            return workflow.validate()

    def write_citekeys(self, mapping: dict[str, str]) -> None:
        self.mapping_path.write_text(
            json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def add_citation(self, paper_id: str, citekey: str) -> None:
        mapping = json.loads(self.mapping_path.read_text(encoding="utf-8"))
        mapping[paper_id] = citekey
        self.write_citekeys(mapping)
        with self.bibliography_path.open("a", encoding="utf-8") as handle:
            handle.write(
                f"\n@misc{{{citekey},\n  title = {{Synthetic paper {paper_id}}},\n}}\n"
            )

    def transition(self, status: str, reason: str | None = None, paper_id: str = "MA-001") -> int:
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            return workflow.transition(paper_id, status, reason)

    def make_full_paper(self, extra_metadata: str = "") -> None:
        self.tracker.write_text(
            self.tracker.read_text(encoding="utf-8").replace("| skimmed |", "| full-paper |"),
            encoding="utf-8",
        )
        note = self.note.read_text(encoding="utf-8").replace(
            "Evidence level：skimmed", "Evidence level：full-paper"
        )
        if extra_metadata:
            note = note.replace("- Status：", extra_metadata + "- Status：")
        self.note.write_text(note, encoding="utf-8")

    def make_archived_without_previous_status(self, previous: str | None = None) -> None:
        self.tracker.write_text(
            self.tracker.read_text(encoding="utf-8").replace("| TO_READ |", "| ARCHIVED |"),
            encoding="utf-8",
        )
        note = self.note.read_text(encoding="utf-8").replace(
            "- Status：TO_READ", "- Status：ARCHIVED"
        )
        if previous is not None:
            lines = note.splitlines(keepends=True)
            for index, line in enumerate(lines):
                if line.startswith("- Status：ARCHIVED"):
                    ending = "\r\n" if line.endswith("\r\n") else "\n"
                    lines.insert(
                        index + 1,
                        "- Previous reading status：" + previous + ending,
                    )
                    break
            note = "".join(lines)
        self.note.write_text(note, encoding="utf-8")

    def test_direct_deep_read_and_history(self):
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", None), 0)
        self.assertIn("TO_READ → DEEP_READ", self.note.read_text(encoding="utf-8"))
        self.assertIn("Evidence level：skimmed", self.note.read_text(encoding="utf-8"))

    def test_archive_and_restore_confirmed_progress(self):
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", None), 0)
            self.assertEqual(workflow.transition("MA-001", "ARCHIVED", "暂缓"), 0)
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", "恢复精读进度"), 0)
        self.assertIn("DEEP_READ → ARCHIVED", self.note.read_text(encoding="utf-8"))

    def test_archive_requires_reason_without_mutation(self):
        original = self.tracker.read_text(encoding="utf-8")
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.transition("MA-001", "ARCHIVED", None), 1)
        self.assertEqual(original, self.tracker.read_text(encoding="utf-8"))

    def test_duplicate_id_title_and_note(self):
        row = self.tracker.read_text(encoding="utf-8").splitlines()[-1]
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write(row + "\n")
        errors = "\n".join(self.check())
        self.assertIn("duplicate paper ID", errors)
        self.assertIn("duplicate paper title", errors)
        self.assertIn("duplicate canonical note path", errors)

    def test_duplicate_source_across_arxiv_versions(self):
        self.note.write_text(self.note.read_text(encoding="utf-8").replace("https://example.com/paper", "https://arxiv.org/abs/2503.13657v1"), encoding="utf-8")
        second = self.note.read_text(encoding="utf-8").replace("MA-001", "MA-002").replace("/abs/2503.13657v1", "/pdf/2503.13657v2.pdf")
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        self.assertTrue(any("duplicate paper source" in e for e in self.check()))

    def test_normalize_source_unifies_arxiv_url_variants(self):
        expected = workflow.normalize_source("https://arxiv.org/abs/2503.13657")
        variants = (
            "https://arxiv.org/abs/2503.13657v1",
            "https://arxiv.org/pdf/2503.13657v2.pdf",
            "https://arxiv.org/html/2503.13657v3",
            "https://export.arxiv.org/abs/2503.13657v2/",
            "https://www.ARXIV.org/pdf/2503.13657v3.pdf#section-3",
            "https://arxiv.org/abs/2503.13657/#references",
        )
        for variant in variants:
            with self.subTest(variant=variant):
                self.assertEqual(workflow.normalize_source(variant), expected)

    def test_normalize_source_unifies_doi_forms(self):
        expected = workflow.normalize_source("10.1609/aaai.v40i40.40652")
        variants = (
            "https://doi.org/10.1609/aaai.v40i40.40652",
            "http://dx.doi.org/10.1609/AAAI.V40I40.40652#sec-3",
            "https://doi.org/10.1609/aaai.v40i40.40652/",
            "doi:10.1609/aaai.v40i40.40652",
        )
        for variant in variants:
            with self.subTest(variant=variant):
                self.assertEqual(workflow.normalize_source(variant), expected)

    def test_normalize_source_canonicalizes_plain_url_host_and_trailing_slash(self):
        self.assertEqual(
            workflow.normalize_source("https://Example.COM/paper/#intro"),
            workflow.normalize_source("https://example.com/paper"),
        )
        self.assertEqual(
            workflow.normalize_source("http://Example.COM/paper?x=1#top"),
            workflow.normalize_source("https://example.com/paper?x=1"),
        )

    def test_validate_recognizes_duplicate_arxiv_html_version(self):
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "https://example.com/paper", "https://arxiv.org/abs/2503.13657v1"
            ),
            encoding="utf-8",
        )
        second = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace("https://arxiv.org/abs/2503.13657v1", "https://arxiv.org/html/2503.13657v3")
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        errors = self.check()
        self.assertTrue(any("duplicate paper source" in e for e in errors))
        self.assertTrue(any("arxiv:2503.13657" in e for e in errors))

    def test_validate_duplicates_same_doi_across_different_homepages(self):
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：", "- DOI：10.1609/AAAI.V40I40.40652\n- Status："
            ),
            encoding="utf-8",
        )
        second = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace("https://example.com/paper", "https://other.example.org/paper")
            .replace(
                "- DOI：10.1609/AAAI.V40I40.40652",
                "- DOI：https://dx.doi.org/10.1609/aaai.v40i40.40652",
            )
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        errors = "\n".join(self.check())
        self.assertIn("duplicate paper source doi:10.1609/aaai.v40i40.40652", errors)

    def test_validate_duplicates_explicit_arxiv_metadata_across_homepages(self):
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：", "- arXiv：2503.13657v2\n- Status："
            ),
            encoding="utf-8",
        )
        second = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace("https://example.com/paper", "https://arxiv.org/html/2503.13657v3")
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        errors = "\n".join(self.check())
        self.assertIn("duplicate paper source arxiv:2503.13657", errors)

    def test_validate_accepts_arxiv_id_metadata_label_and_export_url(self):
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：", "- arXiv ID：arXiv:2503.13657v2\n- Status："
            ),
            encoding="utf-8",
        )
        second = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace(
                "https://example.com/paper",
                "https://export.arxiv.org/pdf/2503.13657.pdf",
            )
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        errors = "\n".join(self.check())
        self.assertIn("duplicate paper source arxiv:2503.13657", errors)

    def test_validate_reports_malformed_source_urls_without_crashing(self):
        original = self.note.read_text(encoding="utf-8")
        for source in (
            "https://[broken",
            "https://",
            "https://example.com:notaport/paper",
            "ftp://example.com/paper",
            "https://example .com/paper",
            "https://example.com/paper extra",
        ):
            with self.subTest(source=source):
                self.note.write_text(
                    original.replace("https://example.com/paper", source),
                    encoding="utf-8",
                )
                errors = "\n".join(self.check())
                self.assertIn("invalid Paper URL", errors)

    def test_validate_reports_invalid_explicit_metadata(self):
        original = self.note.read_text(encoding="utf-8")
        for line, message in (
            ("- DOI：not-a-doi", "invalid DOI metadata"),
            ("- arXiv：not-an-arxiv-id", "invalid arXiv metadata"),
            ("- DOI：https://arxiv.org/abs/2503.13657", "expected a DOI"),
            ("- arXiv：10.1234/not-an-arxiv-id", "expected an arXiv identifier"),
        ):
            with self.subTest(line=line):
                self.note.write_text(
                    original.replace("- Status：", line + "\n- Status："),
                    encoding="utf-8",
                )
                errors = "\n".join(self.check())
                self.assertIn(message, errors)

    def test_validate_does_not_merge_different_arxiv_ids(self):
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "https://example.com/paper", "https://arxiv.org/abs/2503.13657"
            ),
            encoding="utf-8",
        )
        second = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace("2503.13657", "2503.13658")
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        self.add_citation("MA-002", "example2025second")
        self.assertEqual(self.check(), [])

    def test_validate_does_not_merge_similar_titles_or_cross_site_paths(self):
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "https://example.com/paper", "https://publisher-a.example.org/paper/2503.13657"
            ),
            encoding="utf-8",
        )
        second = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace(
                "https://publisher-a.example.org/paper/2503.13657",
                "https://publisher-b.example.org/paper/2503.13657",
            )
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Example sibling | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        self.add_citation("MA-002", "example2025second")
        self.assertEqual(self.check(), [])

    def test_version_metadata_is_independent_from_source_identity(self):
        base = self.note.read_text(encoding="utf-8").replace(
            "https://example.com/paper", "https://arxiv.org/abs/2503.13657v1"
        ).replace("- Status：", "- Version：v1 (abs)\n- Status：")
        self.note.write_text(base, encoding="utf-8")
        second = (
            base.replace("MA-001", "MA-002")
            .replace("v1 (abs)", "v3 (html)")
            .replace("/abs/2503.13657v1", "/html/2503.13657v3")
        )
        (self.root / "notes/second.md").write_text(second, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as f:
            f.write("| MA-002 | 多 Agent | 2025 | Other title | TO_READ | skimmed | [note](notes/second.md) | 阅读 |\n")
        errors = "\n".join(self.check())
        self.assertIn("duplicate paper source arxiv:2503.13657", errors)
        self.assertIn("- Version：v1 (abs)", self.note.read_text(encoding="utf-8"))
        self.assertIn("- Version：v3 (html)", (self.root / "notes/second.md").read_text(encoding="utf-8"))

    def test_optional_artifacts_directory_and_short_note(self):
        (self.root / "artifacts").rmdir()
        self.assertEqual(self.check(), [])

    def test_status_and_evidence_mismatches(self):
        content = self.note.read_text(encoding="utf-8").replace("Status：TO_READ", "Status：SKIMMED").replace("Evidence level：skimmed", "Evidence level：full-paper")
        self.note.write_text(content, encoding="utf-8")
        errors = "\n".join(self.check())
        self.assertIn("status 'SKIMMED' does not match", errors)
        self.assertIn("evidence 'full-paper' does not match", errors)

    def test_readme_allows_generic_status_example_without_paper_id(self):
        (self.root / "README.md").write_text("Example · `TO_READ / skimmed`", encoding="utf-8")
        self.assertEqual(self.check(), [])

    def test_readme_allows_status_definitions_without_paper_id(self):
        (self.root / "README.md").write_text(
            "| Status | 含义 |\n"
            "|---|---|\n"
            "| TO_READ | 已收录，尚未阅读 |\n"
            "| SKIMMED | 已速读 |\n"
            "| DEEP_READ | 已精读 |\n",
            encoding="utf-8",
        )
        self.assertEqual(self.check(), [])

    def test_readme_rejects_per_paper_status_for_each_id_family(self):
        for prefix in ("MA", "CL", "MC", "X", "LS", "RA"):
            with self.subTest(prefix=prefix, form="table"):
                (self.root / "README.md").write_text(
                    f"| {prefix}-001 | DEEP_READ |\n", encoding="utf-8"
                )
                self.assertTrue(any("per-paper status" in e for e in self.check()))
            with self.subTest(prefix=prefix, form="prose"):
                (self.root / "README.md").write_text(
                    f"- `{prefix}-001` 当前状态是 DEEP_READ。\n", encoding="utf-8"
                )
                self.assertTrue(any("per-paper status" in e for e in self.check()))

    def test_readme_rejects_per_paper_evidence_for_each_id_family(self):
        for prefix in ("MA", "CL", "MC", "X", "LS", "RA"):
            with self.subTest(prefix=prefix):
                (self.root / "README.md").write_text(
                    f"- `{prefix}-001`：full-paper\n", encoding="utf-8"
                )
                self.assertTrue(any("per-paper status" in e for e in self.check()))

    def test_readme_rejects_status_copied_next_to_chinese_text(self):
        examples = (
            "MA-001的阅读状态是DEEP_READ。",
            "MA-001的状态为DEEP_READ",
            "MA-001 已DEEP_READ",
            "MA-001 DEEP_READ状态",
            "MA-001 证据级别full-paper",
        )
        for example in examples:
            with self.subTest(example=example):
                (self.root / "README.md").write_text(example + "\n", encoding="utf-8")
                self.assertTrue(any("per-paper status" in e for e in self.check()))

    def test_readme_rejects_chinese_adjacent_status_for_each_id_family(self):
        for prefix in ("MA", "CL", "MC", "X", "LS", "RA"):
            with self.subTest(prefix=prefix):
                (self.root / "README.md").write_text(
                    f"{prefix}-001的阅读状态是DEEP_READ。\n", encoding="utf-8"
                )
                self.assertTrue(any("per-paper status" in e for e in self.check()))

    def test_readme_allows_chinese_text_explaining_status_without_paper_id(self):
        (self.root / "README.md").write_text(
            "状态说明：已读写作DEEP_READ，未读写作TO_READ，核验写作full-paper。\n",
            encoding="utf-8",
        )
        self.assertEqual(self.check(), [])

    def test_legacy_warns_and_never_silently_migrates(self):
        for p in [self.tracker, self.note]:
            p.write_text(p.read_text(encoding="utf-8").replace("TO_READ", "REPRODUCED"), encoding="utf-8")
        self.assertEqual(self.check(), [])
        self.assertTrue(workflow.compatibility_warnings())
        before = self.tracker.read_text(encoding="utf-8")
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", "未知人工进度"), 1)
        self.assertEqual(before, self.tracker.read_text(encoding="utf-8"))

    def test_ai_evidence_does_not_change_human_status(self):
        for p in [self.tracker, self.note]:
            p.write_text(p.read_text(encoding="utf-8").replace("skimmed", "full-paper"), encoding="utf-8")
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：",
                "- Version：v1\n- Evidence locator：Section 3, Table 2\n- Status：",
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.check(), [])
        self.assertIn("Status：TO_READ", self.note.read_text(encoding="utf-8"))

    def test_broken_link_and_duplicate_note_id(self):
        (self.root / "notes/duplicate.md").write_text(self.note.read_text(encoding="utf-8") + "\n[missing](missing.md)\n", encoding="utf-8")
        errors = "\n".join(self.check())
        self.assertIn("duplicate note ID", errors)
        self.assertIn("broken local link", errors)

    def test_validation_is_read_only(self):
        originals = {p: p.read_bytes() for p in [self.tracker, self.note]}
        self.assertEqual(self.check(), [])
        self.assertEqual(originals, {p: p.read_bytes() for p in originals})

    def test_research_files_are_not_required(self):
        self.assertFalse(any(p.startswith(("artifacts/", "research/", "experiments/")) for p in workflow.REQUIRED_FILES))

    def test_readme_standalone_status_is_rejected(self):
        (self.root / "README.md").write_text("| MA-001 | DEEP_READ |", encoding="utf-8")
        self.assertTrue(any("per-paper status" in e for e in self.check()))

    def test_legacy_values_are_not_transition_targets(self):
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            for status in workflow.LEGACY_STATUSES:
                with self.subTest(status=status):
                    self.assertEqual(workflow.transition("MA-001", status, None), 1)

    def test_rereading_does_not_demote_deep_read(self):
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", None), 0)
            self.assertEqual(workflow.transition("MA-001", "SKIMMED", None), 1)

    def test_ls_and_ra_id_families_are_accepted(self) -> None:
        tracker = self.tracker.read_text(encoding="utf-8")
        note = self.note.read_text(encoding="utf-8")
        for prefix in ("LS", "RA"):
            with self.subTest(prefix=prefix):
                paper_id = f"{prefix}-001"
                self.tracker.write_text(tracker.replace("MA-001", paper_id), encoding="utf-8")
                self.note.write_text(note.replace("MA-001", paper_id), encoding="utf-8")
                self.write_citekeys({paper_id: "example2025paper"})
                self.assertEqual(self.check(), [])

    def test_unknown_id_family_is_rejected(self) -> None:
        self.tracker.write_text(
            self.tracker.read_text(encoding="utf-8").replace("MA-001", "ZZ-001"),
            encoding="utf-8",
        )
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace("MA-001", "ZZ-001"),
            encoding="utf-8",
        )
        self.assertTrue(any("invalid paper ID" in error for error in self.check()))

    def test_validate_accepts_explicit_root_and_tracker(self) -> None:
        broken_root = self.root / "missing-root"
        broken_tracker = self.root / "missing-papers.md"
        with mock.patch.object(workflow, "ROOT", broken_root), mock.patch.object(
            workflow, "TRACKER", broken_tracker
        ), mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.validate(self.root, self.tracker), [])

    def test_transition_uses_explicit_root_and_tracker(self) -> None:
        with mock.patch.object(workflow, "ROOT", self.root / "missing-root"), mock.patch.object(
            workflow, "TRACKER", self.root / "missing-papers.md"
        ), mock.patch.object(workflow, "REQUIRED_FILES", set()):
            result = workflow.transition(
                "MA-001", "SKIMMED", None, root=self.root, tracker=self.tracker
            )

        self.assertEqual(result, 0)
        self.assertIn("- Status：SKIMMED", self.note.read_text(encoding="utf-8"))

    def test_staging_skips_restricted_runtime_directories(self) -> None:
        runtime_names = (
            ".tmp",
            ".venv",
            "node_modules",
            "__pycache__",
            ".pytest_cache",
            ".test-tmp",
        )
        for name in runtime_names:
            directory = self.root / name
            directory.mkdir()
            (directory / "local-only.txt").write_text("must not be copied", encoding="utf-8")

        real_copytree = shutil.copytree

        def copy_or_fail(source_file, destination_file):
            relative = Path(source_file).relative_to(self.root)
            if relative.parts[0] in runtime_names:
                raise PermissionError(f"simulated restricted path: {relative}")
            return shutil.copy2(source_file, destination_file)

        def restricted_copytree(source, destination, *args, **kwargs):
            if "copy_function" in kwargs:
                kwargs["copy_function"] = copy_or_fail
            elif len(args) >= 3:
                args = (*args[:2], copy_or_fail, *args[3:])
            else:
                kwargs["copy_function"] = copy_or_fail
            return real_copytree(source, destination, *args, **kwargs)

        with mock.patch.object(workflow, "REQUIRED_FILES", set()), mock.patch.object(
            workflow.shutil, "copytree", restricted_copytree
        ):
            result = workflow.transition("MA-001", "SKIMMED", None)

        self.assertEqual(result, 0)
        self.assertIn("- Status：SKIMMED", self.note.read_text(encoding="utf-8"))
        self.assertEqual(self.check(), [])

    def test_broken_link_reason_fails_without_changing_original_bytes(self) -> None:
        tracker_before = self.tracker.read_bytes()
        note_before = self.note.read_bytes()

        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            result = workflow.transition("MA-001", "ARCHIVED", "见 [缺失](missing.md)")

        self.assertEqual(result, 1)
        self.assertEqual(self.tracker.read_bytes(), tracker_before)
        self.assertEqual(self.note.read_bytes(), note_before)
        self.assertFalse((self.root / "papers.md.lock").exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_second_replace_failure_restores_original_bytes_and_releases_lock(self) -> None:
        tracker_before = self.tracker.read_bytes()
        note_before = self.note.read_bytes()
        original_replace = Path.replace
        replace_calls: list[Path] = []

        def fail_on_second_replace(source: Path, target: Path) -> Path:
            replace_calls.append(target)
            if len(replace_calls) == 2:
                raise OSError("simulated second replace failure")
            return original_replace(source, target)

        with mock.patch.object(workflow, "REQUIRED_FILES", set()), mock.patch.object(
            Path, "replace", fail_on_second_replace
        ):
            result = workflow.transition("MA-001", "SKIMMED", None)

        self.assertEqual(result, 1)
        self.assertEqual(len(replace_calls), 2)
        self.assertEqual(self.tracker.read_bytes(), tracker_before)
        self.assertEqual(self.note.read_bytes(), note_before)
        self.assertFalse((self.root / "papers.md.lock").exists())
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_existing_transition_lock_refuses_without_changing_files(self) -> None:
        lock = self.tracker.with_name(self.tracker.name + ".lock")
        lock.write_text("held by another transition\n", encoding="utf-8")
        tracker_before = self.tracker.read_bytes()
        note_before = self.note.read_bytes()

        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            result = workflow.transition("MA-001", "SKIMMED", None)

        self.assertEqual(result, 1)
        self.assertEqual(lock.read_text(encoding="utf-8"), "held by another transition\n")
        self.assertEqual(self.tracker.read_bytes(), tracker_before)
        self.assertEqual(self.note.read_bytes(), note_before)

    def test_invalid_reason_leaves_both_files_byte_identical(self) -> None:
        tracker_before = self.tracker.read_bytes()
        note_before = self.note.read_bytes()
        for reason in ("", "   ", "证据不足 | 暂停", "第一行\n第二行"):
            with self.subTest(reason=reason):
                with mock.patch.object(workflow, "REQUIRED_FILES", set()):
                    result = workflow.transition("MA-001", "ARCHIVED", reason)
                self.assertEqual(result, 1)
                self.assertEqual(self.tracker.read_bytes(), tracker_before)
                self.assertEqual(self.note.read_bytes(), note_before)
                self.assertFalse((self.root / "papers.md.lock").exists())

    def test_reason_is_written_only_to_history_and_keeps_next_step(self) -> None:
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            result = workflow.transition("MA-001", "ARCHIVED", "证据不足，暂缓")

        self.assertEqual(result, 0)
        row = next(
            line for line in self.tracker.read_text(encoding="utf-8").splitlines()
            if line.startswith("| MA-001 |")
        )
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        self.assertEqual(cells[4], "ARCHIVED")
        self.assertEqual(cells[7], "精读")
        self.assertNotIn("证据不足，暂缓", self.tracker.read_text(encoding="utf-8"))
        self.assertIn("Status TO_READ → ARCHIVED；证据不足，暂缓", self.note.read_text(encoding="utf-8"))
        self.assertEqual(self.check(), [])
        self.assertFalse((self.root / "papers.md.lock").exists())

    def test_repeated_transition_is_idempotent_and_valid(self) -> None:
        with mock.patch.object(workflow, "REQUIRED_FILES", set()):
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", "确认精读"), 0)
            after_first = (self.tracker.read_bytes(), self.note.read_bytes())
            self.assertEqual(workflow.transition("MA-001", "DEEP_READ", "确认精读"), 0)
            self.assertEqual(self.check(), [])

        self.assertEqual((self.tracker.read_bytes(), self.note.read_bytes()), after_first)
        self.assertEqual(self.note.read_text(encoding="utf-8").count("Status TO_READ → DEEP_READ"), 1)
        self.assertEqual(list(self.root.glob("*.tmp")), [])
        self.assertFalse((self.root / "papers.md.lock").exists())

    def test_archive_persists_previous_status_and_rejects_downgrade_restore(self) -> None:
        self.assertEqual(self.transition("DEEP_READ"), 0)
        self.assertEqual(self.transition("ARCHIVED", "暂缓后续阅读"), 0)

        archived_note = self.note.read_text(encoding="utf-8")
        self.assertIn("- Previous reading status：DEEP_READ\n", archived_note)
        self.assertIn("| ARCHIVED |", self.tracker.read_text(encoding="utf-8"))
        self.assertEqual(self.check(), [])
        archived_bytes = (self.tracker.read_bytes(), self.note.read_bytes())

        for target in ("TO_READ", "SKIMMED"):
            with self.subTest(target=target):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    result = self.transition(target, "尝试绕过归档降级")
                self.assertEqual(result, 1)
                self.assertEqual(
                    (self.tracker.read_bytes(), self.note.read_bytes()), archived_bytes
                )
                self.assertIn("Previous reading status", output.getvalue())
        self.assertFalse((self.root / "papers.md.lock").exists())

        self.assertEqual(self.transition("DEEP_READ", "恢复已确认精读进度"), 0)
        restored_note = self.note.read_text(encoding="utf-8")
        self.assertIn("- Status：DEEP_READ\n", restored_note)
        self.assertNotIn("Previous reading status", restored_note)
        self.assertIn("Status ARCHIVED → DEEP_READ", restored_note)
        self.assertIn("Status DEEP_READ → ARCHIVED", restored_note)
        self.assertIn("Status TO_READ → DEEP_READ", restored_note)
        self.assertEqual(self.check(), [])

    def test_skimmed_archive_restores_only_skimmed_across_repeated_archives(self) -> None:
        self.assertEqual(self.transition("SKIMMED"), 0)
        for _ in range(2):
            self.assertEqual(self.transition("ARCHIVED", "暂缓"), 0)
            self.assertIn(
                "- Previous reading status：SKIMMED\n",
                self.note.read_text(encoding="utf-8"),
            )
            self.assertEqual(self.transition("DEEP_READ", "跳级恢复"), 1)
            self.assertEqual(self.transition("SKIMMED", "恢复速读进度"), 0)
            self.assertIn("- Status：SKIMMED\n", self.note.read_text(encoding="utf-8"))
            self.assertNotIn("Previous reading status", self.note.read_text(encoding="utf-8"))

        self.assertEqual(self.transition("DEEP_READ"), 0)
        self.assertEqual(self.transition("ARCHIVED", "再次归档"), 0)
        self.assertIn(
            "- Previous reading status：DEEP_READ\n",
            self.note.read_text(encoding="utf-8"),
        )
        self.assertEqual(self.check(), [])

    def test_restore_requires_previous_status_metadata_and_manual_migration(self) -> None:
        self.make_archived_without_previous_status()
        self.assertEqual(self.check(), [])
        before = (self.tracker.read_bytes(), self.note.read_bytes())
        self.assertTrue(
            any("Previous reading status" in warning for warning in workflow.compatibility_warnings())
        )

        for target in ("TO_READ", "SKIMMED", "DEEP_READ"):
            with self.subTest(target=target):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    result = self.transition(target, "尝试恢复")
                self.assertEqual(result, 1)
                self.assertEqual(
                    (self.tracker.read_bytes(), self.note.read_bytes()), before
                )
                message = output.getvalue()
                self.assertIn("Previous reading status", message)
                self.assertIn("manual migration", message)
        self.assertFalse((self.root / "papers.md.lock").exists())
        output = io.StringIO()
        with mock.patch.object(workflow, "REQUIRED_FILES", set()), contextlib.redirect_stdout(output):
            self.assertEqual(workflow.print_status(), 0)
        self.assertIn("Archived: 1", output.getvalue())
        self.assertIn("Archived previous reading status: missing=1", output.getvalue())

    def test_restore_with_legacy_previous_status_is_refused_without_guessing(self) -> None:
        base_tracker = self.tracker.read_text(encoding="utf-8")
        base_note = self.note.read_text(encoding="utf-8")
        for previous in sorted(workflow.LEGACY_STATUSES):
            with self.subTest(previous=previous):
                self.tracker.write_text(base_tracker, encoding="utf-8")
                self.note.write_text(base_note, encoding="utf-8")
                self.make_archived_without_previous_status(previous)
                self.assertEqual(self.check(), [])
                before = (self.tracker.read_bytes(), self.note.read_bytes())
                self.assertTrue(
                    any(
                        "legacy Previous reading status" in warning
                        for warning in workflow.compatibility_warnings()
                    )
                )
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    result = self.transition("DEEP_READ", "尝试恢复")
                self.assertEqual(result, 1)
                self.assertEqual(
                    (self.tracker.read_bytes(), self.note.read_bytes()), before
                )
                self.assertIn("manual migration", output.getvalue())

    def test_invalid_previous_status_metadata_is_a_validation_error(self) -> None:
        self.make_archived_without_previous_status("ARCHIVED")
        self.assertIn(
            "invalid Previous reading status 'ARCHIVED'",
            "\n".join(self.check()),
        )

    def test_previous_status_metadata_is_removed_on_restore_and_rejected_when_active(self) -> None:
        self.make_archived_without_previous_status("DEEP_READ")
        self.assertEqual(self.check(), [])
        self.assertEqual(self.transition("DEEP_READ", "恢复"), 0)
        self.assertNotIn("Previous reading status", self.note.read_text(encoding="utf-8"))
        self.assertEqual(self.check(), [])
        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：DEEP_READ\n",
                "- Status：DEEP_READ\n- Previous reading status：TO_READ\n",
            ),
            encoding="utf-8",
        )
        self.assertIn("only valid while Status is ARCHIVED", "\n".join(self.check()))

    def test_history_is_inserted_inside_existing_section_and_keeps_later_sections(self) -> None:
        heading = "## 6. Reading History (Optional)"
        appendix = "## 7. Appendix\n\n人工附录，不应被移动。\n"
        self.note.write_text(
            self.note.read_text(encoding="utf-8")
            + "\n"
            + heading
            + "\n\n- 2026-01-01：旧记录仍保留\n\n"
            + appendix,
            encoding="utf-8",
        )
        self.assertEqual(self.transition("SKIMMED"), 0)
        self.assertEqual(self.transition("DEEP_READ"), 0)
        content = self.note.read_text(encoding="utf-8")
        self.assertEqual(content.count(heading), 1)
        self.assertEqual(content[content.index("## 7. Appendix") :], appendix)
        history = content[content.index(heading) : content.index("## 7. Appendix")]
        self.assertIn("- 2026-01-01：旧记录仍保留", history)
        self.assertIn("Status TO_READ → SKIMMED", history)
        self.assertIn("Status SKIMMED → DEEP_READ", history)
        self.assertEqual(self.check(), [])

    def test_existing_history_heading_variants_are_reused_without_rebuilding(self) -> None:
        base_note = self.note.read_text(encoding="utf-8")
        base_tracker = self.tracker.read_text(encoding="utf-8")
        for heading in (
            "## Reading History",
            "## 4. Reading History（可选）",
            "## 3. Reading history",
        ):
            with self.subTest(heading=heading):
                self.tracker.write_text(base_tracker, encoding="utf-8")
                self.note.write_text(
                    base_note
                    + "\n"
                    + heading
                    + "\n\n- 旧记录\n\n## Appendix\n\n附录。\n",
                    encoding="utf-8",
                )
                self.assertEqual(self.transition("SKIMMED"), 0)
                content = self.note.read_text(encoding="utf-8")
                self.assertEqual(content.count(heading), 1)
                self.assertEqual(content.count("## 6. Reading History (Optional)"), 0)
                self.assertIn("Status TO_READ → SKIMMED", content)
                self.assertLess(content.index("- 旧记录"), content.index("Status TO_READ → SKIMMED"))
                self.assertLess(content.index("Status TO_READ → SKIMMED"), content.index("## Appendix"))
                self.assertEqual(content[content.index("## Appendix") :], "## Appendix\n\n附录。\n")
                self.assertEqual(self.check(), [])

    def test_missing_history_section_is_created_once(self) -> None:
        self.assertNotIn("Reading History", self.note.read_text(encoding="utf-8"))
        self.assertEqual(self.transition("SKIMMED"), 0)
        first = self.note.read_text(encoding="utf-8")
        self.assertEqual(first.count("## 6. Reading History (Optional)"), 1)
        self.assertEqual(self.transition("DEEP_READ"), 0)
        content = self.note.read_text(encoding="utf-8")
        self.assertEqual(content.count("## 6. Reading History (Optional)"), 1)
        self.assertIn("Status TO_READ → SKIMMED", content)
        self.assertIn("Status SKIMMED → DEEP_READ", content)
        self.assertLess(content.index("Status TO_READ → SKIMMED"), content.index("Status SKIMMED → DEEP_READ"))
        self.assertEqual(self.check(), [])

    def test_status_reports_archived_count_and_previous_status_distribution(self) -> None:
        second_note = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace("https://example.com/paper", "https://example.com/second")
        )
        (self.root / "notes/second.md").write_text(second_note, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as handle:
            handle.write(
                "| MA-002 | 多 Agent | 2025 | Second | TO_READ | skimmed | "
                "[导读](notes/second.md) | 精读 |\n"
            )
        self.add_citation("MA-002", "example2025second")
        self.assertEqual(self.transition("DEEP_READ", None, "MA-001"), 0)
        self.assertEqual(self.transition("SKIMMED", None, "MA-002"), 0)
        self.assertEqual(self.transition("ARCHIVED", "暂缓", "MA-001"), 0)
        self.assertEqual(self.transition("ARCHIVED", "暂缓", "MA-002"), 0)

        output = io.StringIO()
        with mock.patch.object(workflow, "REQUIRED_FILES", set()), contextlib.redirect_stdout(output):
            result = workflow.print_status()
        self.assertEqual(result, 0)
        text = output.getvalue()
        self.assertIn("Archived: 2", text)
        self.assertIn("Status: ARCHIVED=2", text)
        self.assertIn("Archived previous reading status: DEEP_READ=1, SKIMMED=1", text)
        self.assertIn("TO_READ queue: empty", text)

    def test_status_without_archives_reports_zero_and_no_previous_status(self) -> None:
        output = io.StringIO()
        with mock.patch.object(workflow, "REQUIRED_FILES", set()), contextlib.redirect_stdout(output):
            result = workflow.print_status()
        self.assertEqual(result, 0)
        self.assertIn("Status: TO_READ=1", output.getvalue())
        self.assertIn("Archived: 0", output.getvalue())
        self.assertIn("Archived previous reading status: none", output.getvalue())

    def test_validate_rejects_empty_bibliography(self) -> None:
        for bibliography in ("", "% comment only\n", "@comment{only a comment}\n"):
            with self.subTest(bibliography=bibliography):
                self.bibliography_path.write_text(bibliography, encoding="utf-8")
                self.assertIn(
                    "references/library.bib: no BibTeX entries found",
                    "\n".join(self.check()),
                )

    def test_validate_rejects_duplicate_bibliography_citekeys(self) -> None:
        self.bibliography_path.write_text(
            "@article{example2025paper, title = {First}}\n"
            "@article{example2025paper, title = {Second}}\n",
            encoding="utf-8",
        )
        errors = "\n".join(self.check())
        self.assertIn(
            "references/library.bib: duplicate citekey 'example2025paper'", errors
        )
        self.assertIn("lines 1 and 2", errors)

    def test_validate_rejects_missing_and_orphan_citekey_mappings(self) -> None:
        self.write_citekeys({})
        errors = "\n".join(self.check())
        self.assertIn(
            "references/paper-citekeys.json: missing mapping for paper ID MA-001",
            errors,
        )
        self.assertIn(
            "references/library.bib: orphan citekey 'example2025paper'", errors
        )

        self.write_citekeys({"MA-001": "example2025paper", "MA-999": "example2025other"})
        errors = "\n".join(self.check())
        self.assertIn("references/paper-citekeys.json: orphan paper ID MA-999", errors)
        self.assertIn(
            "references/paper-citekeys.json: citekey 'example2025other' for MA-999 "
            "is missing from references/library.bib",
            errors,
        )

    def test_validate_rejects_mapping_to_a_citekey_absent_from_bibliography(self) -> None:
        self.write_citekeys({"MA-001": "example2025unknown"})
        errors = "\n".join(self.check())
        self.assertIn(
            "references/paper-citekeys.json: citekey 'example2025unknown' for MA-001 "
            "is missing from references/library.bib",
            errors,
        )
        self.assertIn(
            "references/library.bib: orphan citekey 'example2025paper'", errors
        )

    def test_validate_rejects_duplicate_citekey_assignments(self) -> None:
        second_note = (
            self.note.read_text(encoding="utf-8")
            .replace("MA-001", "MA-002")
            .replace("https://example.com/paper", "https://example.com/second")
        )
        (self.root / "notes/second.md").write_text(second_note, encoding="utf-8")
        with self.tracker.open("a", encoding="utf-8") as handle:
            handle.write(
                "| MA-002 | 多 Agent | 2025 | Second | TO_READ | skimmed | "
                "[导读](notes/second.md) | 阅读 |\n"
            )
        self.write_citekeys(
            {"MA-001": "example2025paper", "MA-002": "example2025paper"}
        )
        errors = "\n".join(self.check())
        self.assertIn(
            "references/paper-citekeys.json: duplicate citekey 'example2025paper'",
            errors,
        )

    def test_validate_rejects_duplicate_paper_id_entries_in_mapping(self) -> None:
        self.mapping_path.write_text(
            '{"MA-001": "example2025paper", "MA-001": "example2025paper"}\n',
            encoding="utf-8",
        )
        self.assertIn("duplicate paper ID", "\n".join(self.check()))

    def test_validate_accepts_nested_bibtex_fixture(self) -> None:
        self.bibliography_path.write_text(
            "% leading comment\n"
            "@string{venue = \"NeurIPS\"}\n"
            "@comment{ignored @article{ghost, title = {ghost}}}\n"
            "@article{example2025paper,\n"
            "  title = {Example {Nested {Brace}} title},\n"
            "  note = \"A quoted {value, with comma}\",\n"
            "  % comment inside an entry\n"
            "  year = 2025,\n"
            "}\n",
            encoding="utf-8",
        )
        self.assertEqual(self.check(), [])


    def test_full_paper_requires_version_and_evidence_locator(self) -> None:
        self.make_full_paper()
        errors = "\n".join(self.check())
        self.assertIn("full-paper requires Version metadata", errors)
        self.assertIn(
            "full-paper requires at least one structured Evidence locator", errors
        )

        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：", "- Version：v1\n- Status："
            ),
            encoding="utf-8",
        )
        errors = "\n".join(self.check())
        self.assertNotIn("requires Version metadata", errors)
        self.assertIn(
            "full-paper requires at least one structured Evidence locator", errors
        )

        self.note.write_text(
            self.note.read_text(encoding="utf-8").replace(
                "- Status：", "- Evidence locator：Section 3.2, Table 2\n- Status："
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.check(), [])

    def test_full_paper_rejects_blank_version_and_unstructured_locator(self) -> None:
        self.make_full_paper("- Version：  \n- Evidence locator：见原文\n")
        errors = "\n".join(self.check())
        self.assertIn("full-paper requires Version metadata", errors)
        self.assertIn(
            "full-paper requires at least one structured Evidence locator", errors
        )

    def test_full_paper_accepts_structured_locator_forms(self) -> None:
        self.make_full_paper("- Version：v2\n")
        base = self.note.read_text(encoding="utf-8")
        for locator in (
            "Section 3.2",
            "p. 5",
            "Table 2",
            "Figure 4a",
            "Appendix B",
            "第 3 节",
            "图 2",
        ):
            with self.subTest(locator=locator):
                self.note.write_text(
                    base.replace("- Status：", f"- Evidence locator：{locator}\n- Status："),
                    encoding="utf-8",
                )
                self.assertEqual(self.check(), [])

    def test_skimmed_and_abstract_only_notes_remain_valid_without_version_or_locator(
        self,
    ) -> None:
        original = self.note.read_text(encoding="utf-8")
        self.assertNotIn("Version", original)
        self.assertNotIn("Evidence locator", original)
        self.assertEqual(self.check(), [])

        self.tracker.write_text(
            self.tracker.read_text(encoding="utf-8").replace(
                "| skimmed |", "| abstract-only |"
            ),
            encoding="utf-8",
        )
        self.note.write_text(
            original.replace("Evidence level：skimmed", "Evidence level：abstract-only"),
            encoding="utf-8",
        )
        self.assertEqual(self.check(), [])

    def test_parse_bibtex_handles_nested_braces_quoted_values_and_comments(self) -> None:
        bibtex = (
            "% Leading comment with an @ that is not an entry.\n"
            "@string{venue = \"NeurIPS\"}\n"
            "@comment{ignored @article{ghost, title = {ghost}}}\n"
            "@article{nested-key,\n"
            "  title = {A {Nested {Title}} with {Braces}, and a comma},\n"
            "  note = \"A quoted {protected, value} with a comma\",\n"
            "  % a comment inside the entry with a } brace\n"
            "  year = 2025,\n"
            "}\n"
            "@inproceedings{quoted-key, title = \"Another {Quoted} Title\", year = {2026}}\n"
        )
        entries = workflow.parse_bibtex(bibtex)
        self.assertEqual([entry.key for entry in entries], ["nested-key", "quoted-key"])
        self.assertEqual(entries[0].entry_type, "article")
        self.assertEqual(
            entries[0].fields["title"],
            "A {Nested {Title}} with {Braces}, and a comma",
        )
        self.assertEqual(
            entries[0].fields["note"], "A quoted {protected, value} with a comma"
        )
        self.assertEqual(entries[0].fields["year"], "2025")
        self.assertEqual(entries[1].fields["title"], "Another {Quoted} Title")


    def test_validate_reports_malformed_bibliography_without_crashing(self) -> None:
        self.bibliography_path.write_text(
            "@article{broken, title = {never closed\n", encoding="utf-8"
        )
        self.assertIn(
            "references/library.bib: malformed BibTeX",
            "\n".join(self.check()),
        )

    def test_validate_reports_invalid_citekey_mapping_json_without_crashing(self) -> None:
        self.mapping_path.write_text("{not json", encoding="utf-8")
        self.assertIn(
            "references/paper-citekeys.json: invalid JSON",
            "\n".join(self.check()),
        )

    def test_paper_citekeys_mapping_file_is_required(self) -> None:
        self.mapping_path.unlink()
        self.assertIn(
            "missing required file: references/paper-citekeys.json",
            "\n".join(workflow.validate()),
        )


class RepositoryCitekeyMappingTest(unittest.TestCase):
    def test_repository_mapping_matches_tracker_and_bibliography(self) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        mapping = json.loads(
            (repository_root / "references/paper-citekeys.json").read_text(
                encoding="utf-8"
            )
        )
        tracker_ids = [
            cells[0]
            for _, cells in workflow.table_rows(repository_root / "papers.md")
        ]
        bibliography_keys = [
            entry.key
            for entry in workflow.parse_bibtex(
                (repository_root / "references/library.bib").read_text(encoding="utf-8")
            )
        ]
        self.assertEqual(len(mapping), 30)
        self.assertEqual(set(mapping), set(tracker_ids))
        self.assertEqual(set(mapping.values()), set(bibliography_keys))
        self.assertEqual(len(mapping), len(set(mapping.values())))
        self.assertEqual(len(bibliography_keys), len(set(bibliography_keys)))
        self.assertEqual(len(set(tracker_ids)), len(tracker_ids))


if __name__ == "__main__":
    unittest.main()
