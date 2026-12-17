#!/usr/bin/env python3
"""Validate and operate the paper-reading workflow without third-party packages."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[4]
TRACKER = ROOT / "papers.md"

STATUSES = {"TO_READ", "SKIMMED", "DEEP_READ", "ARCHIVED"}
LEGACY_STATUSES = {"DROPPED", "REPRODUCING", "REPRODUCED"}
EVIDENCE_LEVELS = {"abstract-only", "skimmed", "full-paper"}
LEGACY_EVIDENCE_LEVELS = {"reproduced"}
TRANSITIONS = {
    "TO_READ": {"SKIMMED", "DEEP_READ", "ARCHIVED"},
    "SKIMMED": {"DEEP_READ", "ARCHIVED"},
    "DEEP_READ": {"ARCHIVED"},
    "ARCHIVED": {"TO_READ", "SKIMMED", "DEEP_READ"},
}
REQUIRED_FILES = {
    ".agents/skills/run-agent-paper-workflow/SKILL.md",
    ".github/workflows/validate.yml",
    "AGENTS.md",
    "CONTEXT.md",
    "README.md",
    "WORKFLOW.md",
    "inbox.md",
    "papers.md",
    "references/library.bib",
    "templates/paper-note.md",
}
PAPER_ID_PATTERN = re.compile(r"^(?:MA|CL|MC|X|LS|RA)-\d{3}$")
MARKDOWN_LINK_PATTERN = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
NOTE_LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

# Local runtime, cache, and attachment directories are never part of the validated snapshot.
STAGING_IGNORE_PATTERNS = (
    ".git",
    ".tmp",
    ".test-tmp",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    ".cache",
    ".dsh",
    ".codex",
    ".claude",
    ".idea",
    ".vscode",
    ".ipynb_checkpoints",
    "Zotero",
    "ZoteroProfile",
    "cache",
    "inbox",
    "exports",
    "work",
    "data",
    "models",
    "checkpoints",
    "outputs",
    "traces",
    ".eggs",
    "build",
    "dist",
    "*.egg-info",
)


def _resolve_paths(root: Path | None = None, tracker: Path | None = None) -> tuple[Path, Path]:
    return (
        ROOT if root is None else Path(root),
        TRACKER if tracker is None else Path(tracker),
    )


def table_rows(tracker: Path | None = None) -> list[tuple[int, list[str]]]:
    tracker = TRACKER if tracker is None else tracker
    rows: list[tuple[int, list[str]]] = []
    for line_number, line in enumerate(tracker.read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not cells or cells[0] == "ID" or set(cells[0]) == {"-"}:
            continue
        rows.append((line_number, cells))
    return rows


def validate(root: Path | None = None, tracker: Path | None = None) -> list[str]:
    root, tracker = _resolve_paths(root, tracker)
    errors: list[str] = []
    for relative_path in sorted(REQUIRED_FILES):
        if not (root / relative_path).is_file():
            errors.append(f"missing required file: {relative_path}")

    if not tracker.is_file():
        return errors

    tracker_rows: dict[str, tuple[str, str, Path]] = {}
    titles: set[str] = set()
    sources: set[str] = set()
    note_paths: set[Path] = set()
    for line_number, cells in table_rows(tracker):
        if len(cells) != 8:
            errors.append(f"papers.md:{line_number}: expected 8 columns, found {len(cells)}")
            continue

        paper_id, status, evidence = cells[0], cells[4], cells[5]
        if not PAPER_ID_PATTERN.fullmatch(paper_id):
            errors.append(f"papers.md:{line_number}: invalid paper ID {paper_id!r}")
        elif paper_id in tracker_rows:
            errors.append(f"papers.md:{line_number}: duplicate paper ID {paper_id}")

        if status not in STATUSES | LEGACY_STATUSES:
            errors.append(f"papers.md:{line_number}: invalid status {status!r}")
        if evidence not in EVIDENCE_LEVELS | LEGACY_EVIDENCE_LEVELS:
            errors.append(f"papers.md:{line_number}: invalid evidence level {evidence!r}")

        title = re.sub(r"[^\w]", "", cells[3].casefold())
        if title in titles:
            errors.append(f"papers.md:{line_number}: duplicate paper title {cells[3]!r}")
        titles.add(title)
        link_match = NOTE_LINK_PATTERN.search(cells[6])
        if not link_match:
            errors.append(f"papers.md:{line_number}: note column has no Markdown link")
            continue
        note_path = root / link_match.group(1)
        if note_path.resolve() in note_paths:
            errors.append(f"papers.md:{line_number}: duplicate canonical note path")
        note_paths.add(note_path.resolve())
        if not note_path.is_file():
            errors.append(f"papers.md:{line_number}: missing note {link_match.group(1)!r}")
        tracker_rows[paper_id] = (status, evidence, note_path)

    note_ids: set[str] = set()
    for note in sorted((root / "notes").rglob("*.md")):
        content = note.read_text(encoding="utf-8")
        relative_path = note.relative_to(root)

        id_match = re.search(r"^- ID：\s*(\S+)", content, re.MULTILINE)
        if not id_match:
            errors.append(f"{relative_path}: missing metadata ID")
            continue
        paper_id = id_match.group(1)
        if paper_id in note_ids:
            errors.append(f"{relative_path}: duplicate note ID {paper_id}")
        note_ids.add(paper_id)

        if paper_id not in tracker_rows:
            errors.append(f"{relative_path}: ID {paper_id} is absent from papers.md")
            continue

        note_status_match = re.search(r"^- Status：\s*([A-Z_]+)", content, re.MULTILINE)
        note_evidence_match = re.search(
            r"^- Evidence level：\s*([a-z-]+)", content, re.MULTILINE
        )
        tracker_status, tracker_evidence, tracker_note = tracker_rows[paper_id]

        if not note_status_match:
            errors.append(f"{relative_path}: missing metadata Status")
        elif note_status_match.group(1) != tracker_status:
            errors.append(
                f"{relative_path}: status {note_status_match.group(1)!r} "
                f"does not match tracker {tracker_status!r}"
            )

        if not note_evidence_match:
            errors.append(f"{relative_path}: missing metadata Evidence level")
        elif note_evidence_match.group(1) != tracker_evidence:
            errors.append(
                f"{relative_path}: evidence {note_evidence_match.group(1)!r} "
                f"does not match tracker {tracker_evidence!r}"
            )

        if note.resolve() != tracker_note.resolve():
            errors.append(f"{relative_path}: tracker points to a different note")
        source_match = re.search(r"^- Paper：\s*(https?://\S+)", content, re.MULTILINE)
        if source_match:
            url = urlsplit(source_match.group(1))
            path = url.path.rstrip("/")
            if url.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
                path = re.sub(r"^/(abs|pdf)/", "/abs/", path)
                path = re.sub(r"(?:v\d+)?(?:\.pdf)?$", "", path)
                source = "arxiv.org" + path
            else:
                source = urlunsplit(("https", url.netloc.lower(), path, url.query, ""))
            if source in sources:
                errors.append(f"{relative_path}: duplicate paper source {source}")
            sources.add(source)
        if not source_match:
            errors.append(f"{relative_path}: Paper must use an HTTP(S) source URL")

    for paper_id in sorted(set(tracker_rows) - note_ids):
        errors.append(f"papers.md: {paper_id} has no canonical note under notes/")

    for artifact_dir in sorted((root / "artifacts").glob("*")):
        if artifact_dir.is_dir() and not PAPER_ID_PATTERN.fullmatch(artifact_dir.name):
            errors.append(f"artifacts/{artifact_dir.name}: directory must use a paper ID")
        elif artifact_dir.is_dir() and artifact_dir.name not in tracker_rows:
            errors.append(
                f"artifacts/{artifact_dir.name}: paper ID is absent from papers.md"
            )

    for markdown_file in sorted(root.rglob("*.md")):
        if ".git" in markdown_file.parts:
            continue
        content = markdown_file.read_text(encoding="utf-8")
        for target in MARKDOWN_LINK_PATTERN.findall(content):
            target = target.strip().strip("<>").split("#", 1)[0]
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            if not (markdown_file.parent / target).resolve().exists():
                relative_path = markdown_file.relative_to(root)
                errors.append(f"{relative_path}: broken local link {target!r}")

    readme = root / "README.md"
    if readme.is_file():
        content = readme.read_text(encoding="utf-8")
        status_pattern = r"\b(?:TO_READ|SKIMMED|DEEP_READ|ARCHIVED|DROPPED|REPRODUCING|REPRODUCED)\b"
        if re.search(status_pattern + r"\s*/\s*[a-z-]+", content) or any(
            re.search(r"\b(?:MA|CL|MC|X)-\d{3}\b", line) and re.search(status_pattern, line)
            for line in content.splitlines()
        ):
            errors.append("README.md: per-paper status/evidence must only be maintained in papers.md")
    return errors


def compatibility_warnings(tracker: Path | None = None) -> list[str]:
    warnings = []
    for _, cells in table_rows(tracker):
        if len(cells) == 8 and (cells[4] in LEGACY_STATUSES or cells[5] in LEGACY_EVIDENCE_LEVELS):
            warnings.append(f"{cells[0]}: legacy {cells[4]} / {cells[5]}; explicit migration required (WORKFLOW.md)")
    return warnings


def print_validation(root: Path | None = None, tracker: Path | None = None) -> int:
    errors = validate(root, tracker)
    if errors:
        print("Repository validation failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    for warning in compatibility_warnings(tracker):
        print(f"Warning: {warning}")
    print(f"Repository validation passed: {len(table_rows(tracker))} papers checked.")
    return 0


def print_status() -> int:
    errors = validate()
    if errors:
        print("Cannot summarize an invalid repository. Run the validate command.")
        return 1

    rows = [cells for _, cells in table_rows()]
    status_counts = Counter(cells[4] for cells in rows)
    evidence_counts = Counter(cells[5] for cells in rows)
    for warning in compatibility_warnings():
        print(f"Warning: {warning}")
    print(f"Papers: {len(rows)}")
    print("Status: " + ", ".join(f"{key}={status_counts[key]}" for key in sorted(status_counts)))
    print(
        "Evidence: "
        + ", ".join(f"{key}={evidence_counts[key]}" for key in sorted(evidence_counts))
    )
    queue = [cells[0] for cells in rows if cells[4] == "TO_READ"]
    print("TO_READ queue: " + (", ".join(queue) if queue else "empty"))
    return 0


def transition_lock_path(tracker: Path | None = None) -> Path:
    tracker = TRACKER if tracker is None else Path(tracker)
    return tracker.with_name(tracker.name + ".lock")


def transition(
    paper_id: str,
    new_status: str,
    reason: str | None,
    *,
    root: Path | None = None,
    tracker: Path | None = None,
) -> int:
    """Apply one transition under an exclusive lock, validating staged content first."""
    root, tracker = _resolve_paths(root, tracker)
    lock_path = transition_lock_path(tracker)
    try:
        lock_file = lock_path.open("x", encoding="utf-8")
    except FileExistsError:
        print(f"Another transition is already in progress: {lock_path}")
        return 1
    except OSError as error:
        print(f"Cannot create transition lock {lock_path}: {error}")
        return 1
    try:
        with lock_file:
            lock_file.write(f"pid={os.getpid()}\n")
        return _transition_locked(paper_id, new_status, reason, root, tracker)
    finally:
        lock_path.unlink(missing_ok=True)


def _staged_validation_errors(
    root: Path,
    tracker: Path,
    note_path: Path,
    tracker_content: str,
    note_content: str,
) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="arle-transition-") as staging_dir:
        staging_root = Path(staging_dir) / "root"
        shutil.copytree(
            root,
            staging_root,
            ignore=shutil.ignore_patterns(*STAGING_IGNORE_PATTERNS),
        )
        try:
            staged_tracker = staging_root / tracker.resolve().relative_to(root.resolve())
        except ValueError:
            staged_tracker = Path(staging_dir) / tracker.name
        staged_note = staging_root / note_path.resolve().relative_to(root.resolve())
        staged_tracker.write_text(tracker_content, encoding="utf-8")
        staged_note.write_text(note_content, encoding="utf-8")
        return validate(root=staging_root, tracker=staged_tracker)


def _replace_with_rollback(
    tracker: Path,
    note_path: Path,
    tracker_content: str,
    note_content: str,
) -> str | None:
    """Replace tracker then note; restore recorded bytes on an Exception."""
    original_tracker = tracker.read_bytes()
    original_note = note_path.read_bytes()
    tracker_tmp = tracker.with_name(tracker.name + ".tmp")
    note_tmp = note_path.with_name(note_path.name + ".tmp")
    try:
        tracker_tmp.write_text(tracker_content, encoding="utf-8")
        note_tmp.write_text(note_content, encoding="utf-8")
        tracker_tmp.replace(tracker)
        note_tmp.replace(note_path)
    except Exception as error:
        try:
            tracker.write_bytes(original_tracker)
            note_path.write_bytes(original_note)
        except OSError as rollback_error:
            return (
                "Transition failed and the original files could not be fully restored: "
                f"{rollback_error}"
            )
        return f"Transition failed; original file contents restored: {error}"
    finally:
        tracker_tmp.unlink(missing_ok=True)
        note_tmp.unlink(missing_ok=True)
    return None


def _transition_locked(
    paper_id: str,
    new_status: str,
    reason: str | None,
    root: Path,
    tracker: Path,
) -> int:
    errors = validate(root, tracker)
    if errors:
        print("Refusing to update an invalid repository. Run validate first.")
        return 1

    if new_status not in STATUSES:
        print(f"Unknown status: {new_status}")
        return 1

    lines = tracker.read_text(encoding="utf-8").splitlines()
    matched_index: int | None = None
    matched_cells: list[str] | None = None
    for index, line in enumerate(lines):
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells and cells[0] == paper_id:
            matched_index, matched_cells = index, cells
            break

    if matched_index is None or matched_cells is None:
        print(f"Paper ID not found: {paper_id}")
        return 1

    old_status = matched_cells[4]
    if new_status == old_status:
        print(f"{paper_id} is already {new_status}.")
        return 0
    if old_status in LEGACY_STATUSES:
        print("Legacy status requires explicit manual migration with user-confirmed reading progress; see WORKFLOW.md.")
        return 1
    if new_status not in TRANSITIONS[old_status]:
        allowed = ", ".join(sorted(TRANSITIONS[old_status])) or "none"
        print(f"Invalid transition {old_status} -> {new_status}; allowed: {allowed}")
        return 1
    if (old_status == "ARCHIVED" or new_status == "ARCHIVED") and not reason:
        print("Archive/restore requires --reason, preserving prior reading progress.")
        return 1
    if reason is not None:
        reason = reason.strip()
        if not reason:
            print("--reason must not be empty.")
            return 1
        if any(character in reason for character in ("|", "\n", "\r")):
            print("--reason must be a single Markdown-table-safe line without '|'.")
            return 1

    note_match = NOTE_LINK_PATTERN.search(matched_cells[6])
    if not note_match:
        print(f"Cannot resolve canonical note for {paper_id}")
        return 1
    note_path = root / note_match.group(1)
    note_content = note_path.read_text(encoding="utf-8")
    updated_note, substitutions = re.subn(
        r"(^- Status：\s*).*$",
        rf"\g<1>{new_status}",
        note_content,
        count=1,
        flags=re.MULTILINE,
    )
    if substitutions != 1:
        print(f"Could not update Status metadata in {note_path.relative_to(root)}")
        return 1

    history = f"- {date.today().isoformat()}：Status {old_status} → {new_status}"
    if reason:
        history += f"；{reason}"
    if "## 6. Reading History" not in updated_note:
        updated_note = updated_note.rstrip() + "\n\n## 6. Reading History (Optional)\n"
    updated_note = updated_note.rstrip() + "\n\n" + history + "\n"

    matched_cells[4] = new_status
    lines[matched_index] = "| " + " | ".join(matched_cells) + " |"

    tracker_content = "\n".join(lines) + "\n"
    staging_errors = _staged_validation_errors(
        root, tracker, note_path, tracker_content, updated_note
    )
    if staging_errors:
        print("Refusing to update: the staged transition fails validation.")
        for error in staging_errors:
            print(f"- {error}")
        return 1

    failure = _replace_with_rollback(
        tracker, note_path, tracker_content, updated_note
    )
    if failure:
        print(failure)
        return 1

    print(f"Transitioned {paper_id}: {old_status} -> {new_status}")
    return print_validation(root=root, tracker=tracker)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate", help="validate repository structure and metadata")
    subparsers.add_parser("status", help="summarize paper status and evidence levels")
    transition_parser = subparsers.add_parser("transition", help="apply a valid status transition")
    transition_parser.add_argument("paper_id")
    transition_parser.add_argument("new_status")
    transition_parser.add_argument(
        "--reason", help="record why the transition is being made in the note history"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.command == "validate":
        return print_validation()
    if args.command == "status":
        return print_status()
    return transition(args.paper_id, args.new_status, args.reason)


if __name__ == "__main__":
    sys.exit(main())
