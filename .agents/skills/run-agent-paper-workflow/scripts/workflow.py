#!/usr/bin/env python3
"""Validate and operate the paper-reading workflow without third-party packages."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[4]
TRACKER = ROOT / "papers.md"

STATUSES = {"TO_READ", "SKIMMED", "DEEP_READ", "ARCHIVED"}
LEGACY_STATUSES = {"DROPPED", "REPRODUCING", "REPRODUCED"}
EVIDENCE_LEVELS = {"abstract-only", "skimmed", "full-paper"}
LEGACY_EVIDENCE_LEVELS = {"reproduced"}
# Status and evidence tokens derived from the validator sets; README may not copy them per paper.
# ASCII-only boundaries catch tokens glued to CJK text, which Python's Unicode \b would miss.
README_DYNAMIC_STATE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    + "|".join(
        re.escape(value)
        for value in sorted(
            STATUSES | LEGACY_STATUSES | EVIDENCE_LEVELS | LEGACY_EVIDENCE_LEVELS
        )
    )
    + r")(?![A-Za-z0-9_])"
)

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
    "references/paper-citekeys.json",
    "templates/paper-note.md",
}
BIBLIOGRAPHY_FILE = "references/library.bib"
CITEKEY_MAPPING_FILE = "references/paper-citekeys.json"
PAPER_ID_PATTERN = re.compile(r"^(?:MA|CL|MC|X|LS|RA)-\d{3}$")
# Derived from PAPER_ID_PATTERN so README checks cover every ID family.
PAPER_ID_IN_TEXT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])"
    + PAPER_ID_PATTERN.pattern.removeprefix("^").removesuffix("$")
    + r"(?![A-Za-z0-9_-])"
)

MARKDOWN_LINK_PATTERN = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
NOTE_LINK_PATTERN = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
READING_STATUSES = frozenset(STATUSES - {"ARCHIVED"})
PREVIOUS_STATUS_LINE_PATTERN = re.compile(
    r"^- Previous reading status[：:].*$", re.MULTILINE
)
PREVIOUS_STATUS_VALUE_PATTERN = re.compile(
    r"^- Previous reading status[：:][ \t]*([A-Za-z_]+)", re.MULTILINE
)
HISTORY_HEADING_PATTERN = re.compile(
    r"^##\s+(?:[0-9]+[.)、]\s*)?(?:Reading\s+History|阅读历史)(?:\s|$|[（(])",
    re.IGNORECASE,
)
ARXIV_HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "export.arxiv.org"})
DOI_HOSTS = frozenset({"doi.org", "dx.doi.org", "www.doi.org"})
DOI_PATTERN = re.compile(r"^10\.\d{4,9}/\S+$")
ARXIV_ID_PATTERN = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})"
ARXIV_BARE_ID_PATTERN = re.compile(
    rf"^({ARXIV_ID_PATTERN})(?:v\d+)?(?:\.pdf)?$", re.IGNORECASE
)
ARXIV_PAPER_PATH_PATTERN = re.compile(
    rf"^/(?:abs|pdf|html)/({ARXIV_ID_PATTERN})(?:v\d+)?(?:\.pdf)?/?$",
    re.IGNORECASE,
)
DOI_METADATA_PATTERN = re.compile(r"^- DOI[：:]\s*(.+?)\s*$", re.MULTILINE)
ARXIV_METADATA_PATTERN = re.compile(
    r"^- arXiv(?:\s+ID)?[：:]\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE
)
EVIDENCE_LOCATOR_PATTERN = re.compile(
    r"^- Evidence locator[：:][ \t]*(.*?)\s*$", re.MULTILINE
)
EVIDENCE_LOCATOR_MARKER_PATTERN = re.compile(
    r"§|\d|[表图]|节|页|章|附录|"
    r"\b(?:sections?|secs?|pages?|p|pp|tables?|tabs?|figures?|figs?|appendix|appendices|chapters?)\b",
    re.IGNORECASE,
)
VERSION_METADATA_PATTERN = re.compile(
    r"^- Version[：:][ \t]*(\S.*?)\s*$", re.MULTILINE
)
METADATA_IDENTITY_PATTERNS = (
    ("DOI", DOI_METADATA_PATTERN, "doi:", "a DOI"),
    ("arXiv", ARXIV_METADATA_PATTERN, "arxiv:", "an arXiv identifier"),
)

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


class BibTeXParseError(ValueError):
    """Raised when a BibTeX entry cannot be scanned."""


class BibTeXEntry(NamedTuple):
    entry_type: str
    key: str
    fields: dict[str, str]
    line: int = 0


_BIBTEX_SPECIAL_ENTRY_TYPES = frozenset({"comment", "preamble", "string"})
_BIBTEX_ENTRY_HEADER_PATTERN = re.compile(r"@\s*([A-Za-z]+)\s*")
_BIBTEX_BARE_VALUE_PATTERN = re.compile(r"[^\s,#{}()\"=]+")


def _bibtex_line_number(text: str, index: int) -> int:
    return text.count("\n", 0, max(0, index)) + 1


def _bibtex_error(message: str, text: str, index: int) -> BibTeXParseError:
    return BibTeXParseError(f"{message} (line {_bibtex_line_number(text, index)})")


def _skip_bibtex_blanks(text: str, index: int) -> int:
    length = len(text)
    while index < length:
        character = text[index]
        if character.isspace():
            index += 1
        elif character == "%":
            newline = text.find("\n", index)
            index = length if newline < 0 else newline + 1
        else:
            break
    return index


def _read_bibtex_braced_value(text: str, index: int) -> tuple[str, int]:
    start = index + 1
    depth = 1
    cursor = start
    length = len(text)
    while cursor < length:
        character = text[cursor]
        if character == "\\":
            cursor += 2
            continue
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return text[start:cursor], cursor + 1
        cursor += 1
    raise _bibtex_error("unterminated braced value", text, index)


def _read_bibtex_quoted_value(text: str, index: int) -> tuple[str, int]:
    start = index + 1
    depth = 0
    cursor = start
    length = len(text)
    while cursor < length:
        character = text[cursor]
        if character == "\\":
            cursor += 2
            continue
        if character == "{":
            depth += 1
        elif character == "}":
            if depth:
                depth -= 1
        elif character == '"' and depth == 0:
            return text[start:cursor], cursor + 1
        cursor += 1
    raise _bibtex_error("unterminated quoted value", text, index)


def _parse_bibtex_value(text: str, index: int) -> tuple[str, int]:
    parts: list[str] = []
    length = len(text)
    while True:
        index = _skip_bibtex_blanks(text, index)
        if index >= length:
            raise _bibtex_error("missing field value", text, index)
        if text[index] == "{":
            value, index = _read_bibtex_braced_value(text, index)
        elif text[index] == '"':
            value, index = _read_bibtex_quoted_value(text, index)
        else:
            match = _BIBTEX_BARE_VALUE_PATTERN.match(text, index)
            if match is None:
                raise _bibtex_error("missing field value", text, index)
            value = match.group(0)
            index = match.end()
        parts.append(value)
        after = _skip_bibtex_blanks(text, index)
        if after < length and text[after] == "#":
            index = after + 1
            continue
        return "".join(parts), index


def _skip_bibtex_balanced(text: str, index: int, opener: str, closer: str) -> int:
    depth = 1
    cursor = index + 1
    length = len(text)
    while cursor < length:
        character = text[cursor]
        if character == "\\":
            cursor += 2
            continue
        if character == opener:
            depth += 1
        elif character == closer:
            depth -= 1
            if depth == 0:
                return cursor + 1
        cursor += 1
    raise _bibtex_error("unterminated entry", text, index)


def _parse_bibtex_entry(
    text: str, entry_type: str, opener_index: int, opener: str, closer: str
) -> tuple[BibTeXEntry, int]:
    length = len(text)
    index = _skip_bibtex_blanks(text, opener_index + 1)
    key_start = index
    while index < length and text[index] not in ",}" and text[index] != closer:
        index += 1
    key = text[key_start:index].strip()
    if not key or any(character.isspace() for character in key):
        raise _bibtex_error("missing or invalid citekey", text, key_start)
    index = _skip_bibtex_blanks(text, index)
    if index >= length:
        raise _bibtex_error(f"unterminated entry for citekey {key!r}", text, opener_index)
    if text[index] == closer:
        return BibTeXEntry(entry_type, key, {}), index + 1
    if text[index] != ",":
        raise _bibtex_error(f"expected ',' after citekey {key!r}", text, index)
    index += 1
    fields: dict[str, str] = {}
    while True:
        index = _skip_bibtex_blanks(text, index)
        if index >= length:
            raise _bibtex_error(f"unterminated entry for citekey {key!r}", text, opener_index)
        character = text[index]
        if character == closer:
            return BibTeXEntry(entry_type, key, fields), index + 1
        if character == ",":
            index += 1
            continue
        field_start = index
        while (
            index < length
            and text[index] not in '=,{}()"'
            and not text[index].isspace()
        ):
            index += 1
        field_name = text[field_start:index].lower()
        if not field_name:
            raise _bibtex_error(
                f"expected a field name for citekey {key!r}", text, index
            )
        index = _skip_bibtex_blanks(text, index)
        if index >= length or text[index] != "=":
            raise _bibtex_error(
                f"expected '=' after field {field_name!r} for citekey {key!r}",
                text,
                index,
            )
        index = _skip_bibtex_blanks(text, index + 1)
        value, index = _parse_bibtex_value(text, index)
        fields[field_name] = value
        index = _skip_bibtex_blanks(text, index)
        if index >= length:
            raise _bibtex_error(
                f"unterminated entry for citekey {key!r}", text, opener_index
            )
        if text[index] == closer:
            return BibTeXEntry(entry_type, key, fields), index + 1
        if text[index] != ",":
            raise _bibtex_error(
                f"expected ',' or {closer!r} after field {field_name!r} "
                f"for citekey {key!r}",
                text,
                index,
            )
        index += 1


def parse_bibtex(text: str) -> list[BibTeXEntry]:
    """Parse BibTeX entries, handling nested braces, quoted values and comments."""
    entries: list[BibTeXEntry] = []
    index = 0
    length = len(text)
    while index < length:
        character = text[index]
        if character == "%":
            newline = text.find("\n", index)
            index = length if newline < 0 else newline + 1
            continue
        if character != "@":
            index += 1
            continue
        header = _BIBTEX_ENTRY_HEADER_PATTERN.match(text, index)
        if header is None:
            index += 1
            continue
        opener_index = _skip_bibtex_blanks(text, header.end())
        if opener_index >= length or text[opener_index] not in "{(":
            index += 1
            continue
        entry_type = header.group(1).lower()
        opener = text[opener_index]
        closer = "}" if opener == "{" else ")"
        if entry_type in _BIBTEX_SPECIAL_ENTRY_TYPES:
            index = _skip_bibtex_balanced(text, opener_index, opener, closer)
            continue
        entry, index = _parse_bibtex_entry(
            text, entry_type, opener_index, opener, closer
        )
        entries.append(entry._replace(line=_bibtex_line_number(text, opener_index)))
    return entries


def _format_bibtex_lines(lines: list[int]) -> str:
    if len(lines) == 2:
        return f"{lines[0]} and {lines[1]}"
    return ", ".join(str(line) for line in lines)


def _load_citekey_mapping(path: Path, errors: list[str]) -> dict[str, str] | None:
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        errors.append(f"{CITEKEY_MAPPING_FILE}: cannot read mapping: {error}")
        return None
    duplicate_keys: list[str] = []

    def collect_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                duplicate_keys.append(key)
            result[key] = value
        return result

    try:
        mapping = json.loads(content, object_pairs_hook=collect_pairs)
    except json.JSONDecodeError as error:
        errors.append(f"{CITEKEY_MAPPING_FILE}: invalid JSON: {error}")
        return None

    for key in sorted(set(duplicate_keys)):
        errors.append(f"{CITEKEY_MAPPING_FILE}: duplicate paper ID mapping for {key}")
    if not isinstance(mapping, dict):
        errors.append(
            f"{CITEKEY_MAPPING_FILE}: expected a JSON object mapping paper IDs to citekeys"
        )
        return None

    cleaned: dict[str, str] = {}
    for paper_id, citekey in mapping.items():
        if not isinstance(citekey, str) or not citekey.strip():
            errors.append(
                f"{CITEKEY_MAPPING_FILE}: invalid citekey for paper ID {paper_id}: "
                "expected a non-empty string"
            )
            continue
        cleaned[paper_id] = citekey.strip()
    return cleaned


def _citekey_validation_errors(root: Path, paper_ids: set[str]) -> list[str]:
    bibliography_path = root / BIBLIOGRAPHY_FILE
    mapping_path = root / CITEKEY_MAPPING_FILE
    if not bibliography_path.is_file() or not mapping_path.is_file():
        return []

    errors: list[str] = []
    try:
        bibliography = bibliography_path.read_text(encoding="utf-8")
        entries = parse_bibtex(bibliography)
    except (OSError, UnicodeDecodeError) as error:
        return [f"{BIBLIOGRAPHY_FILE}: cannot read bibliography: {error}"]
    except BibTeXParseError as error:
        return [f"{BIBLIOGRAPHY_FILE}: malformed BibTeX: {error}"]
    if not entries:
        return [f"{BIBLIOGRAPHY_FILE}: no BibTeX entries found"]

    counts = Counter(entry.key for entry in entries)
    for key in sorted(key for key, count in counts.items() if count > 1):
        lines = sorted(entry.line for entry in entries if entry.key == key)
        errors.append(
            f"{BIBLIOGRAPHY_FILE}: duplicate citekey {key!r} "
            f"(lines {_format_bibtex_lines(lines)})"
        )

    bibliography_keys = set(counts)
    mapping = _load_citekey_mapping(mapping_path, errors)
    if mapping is None:
        return errors

    for paper_id in sorted(paper_ids - set(mapping)):
        errors.append(
            f"{CITEKEY_MAPPING_FILE}: missing mapping for paper ID {paper_id}"
        )
    for paper_id in sorted(set(mapping) - paper_ids):
        errors.append(
            f"{CITEKEY_MAPPING_FILE}: orphan paper ID {paper_id} has no entry in papers.md"
        )

    citekey_owners: dict[str, list[str]] = {}
    for paper_id, citekey in mapping.items():
        citekey_owners.setdefault(citekey, []).append(paper_id)
    for citekey, owners in sorted(citekey_owners.items()):
        if len(owners) > 1:
            errors.append(
                f"{CITEKEY_MAPPING_FILE}: duplicate citekey {citekey!r} mapped to "
                f"multiple paper IDs: {', '.join(sorted(owners))}"
            )
    for paper_id, citekey in sorted(mapping.items()):
        if citekey not in bibliography_keys:
            errors.append(
                f"{CITEKEY_MAPPING_FILE}: citekey {citekey!r} for {paper_id} "
                f"is missing from {BIBLIOGRAPHY_FILE}"
            )
    mapped_keys = set(mapping.values())
    for citekey in sorted(bibliography_keys - mapped_keys):
        errors.append(
            f"{BIBLIOGRAPHY_FILE}: orphan citekey {citekey!r} has no paper ID mapping"
        )
    return errors



def _doi_identity(identifier: str) -> str:
    candidate = identifier.strip().strip("<>").strip()
    if candidate.casefold().startswith("doi:"):
        candidate = candidate.split(":", 1)[1].strip()
    candidate = candidate.rstrip("/")
    if not DOI_PATTERN.fullmatch(candidate):
        raise ValueError(f"not a recognized DOI: {identifier!r}")
    return "doi:" + candidate.casefold()


def _arxiv_identity(identifier: str) -> str:
    candidate = identifier.strip()
    if candidate.casefold().startswith("arxiv:"):
        candidate = candidate.split(":", 1)[1].strip()
    match = ARXIV_BARE_ID_PATTERN.fullmatch(candidate)
    if not match:
        raise ValueError(f"not a recognized arXiv identifier: {identifier!r}")
    return "arxiv:" + match.group(1).lower()


def normalize_source(source: str) -> str:
    """Return a canonical identity for a paper source URL or identifier."""
    if not isinstance(source, str):
        raise ValueError("source must be text")
    value = source.strip().strip("<>").strip()
    if not value:
        raise ValueError("empty source")
    if value.casefold().startswith("doi:"):
        return _doi_identity(value)
    if DOI_PATTERN.fullmatch(value.rstrip("/")):
        return _doi_identity(value)
    if value.casefold().startswith("arxiv:"):
        return _arxiv_identity(value)
    if ARXIV_BARE_ID_PATTERN.fullmatch(value):
        return _arxiv_identity(value)
    if any(character.isspace() for character in value):
        raise ValueError("URL must not contain whitespace")
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower().rstrip(".")
        port = url.port
    except ValueError as error:
        raise ValueError(f"malformed URL: {error}") from error
    if url.scheme.lower() not in {"http", "https"} or not host:
        raise ValueError("source must be an HTTP(S) URL, a DOI, or an arXiv identifier")
    if host in ARXIV_HOSTS:
        match = ARXIV_PAPER_PATH_PATTERN.fullmatch(url.path)
        if not match:
            raise ValueError(f"not a recognized arXiv paper path: {url.path!r}")
        return "arxiv:" + match.group(1).lower()
    if host in DOI_HOSTS:
        return _doi_identity(unquote(url.path.lstrip("/")))
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit(("https", netloc, url.path.rstrip("/"), url.query, ""))


def _metadata_source_identities(
    content: str, relative_path: Path, errors: list[str]
) -> set[str]:
    identities: set[str] = set()
    for label, pattern, prefix, expected in METADATA_IDENTITY_PATTERNS:
        for match in pattern.finditer(content):
            raw_value = match.group(1).strip()
            try:
                identity = normalize_source(raw_value)
            except ValueError as error:
                errors.append(
                    f"{relative_path}: invalid {label} metadata {raw_value!r}: {error}"
                )
                continue
            if not identity.startswith(prefix):
                errors.append(
                    f"{relative_path}: invalid {label} metadata {raw_value!r}: "
                    f"expected {expected}"
                )
                continue
            identities.add(identity)
    return identities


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
    sources: dict[str, str] = {}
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

        if (
            tracker_evidence == "full-paper"
            or (note_evidence_match and note_evidence_match.group(1) == "full-paper")
        ):
            if not VERSION_METADATA_PATTERN.search(content):
                errors.append(f"{relative_path}: full-paper requires Version metadata")
            locators = EVIDENCE_LOCATOR_PATTERN.findall(content)
            if not any(
                EVIDENCE_LOCATOR_MARKER_PATTERN.search(locator) for locator in locators
            ):
                errors.append(
                    f"{relative_path}: full-paper requires at least one structured "
                    "Evidence locator (section/page/table/figure)"
                )
        if note.resolve() != tracker_note.resolve():
            errors.append(f"{relative_path}: tracker points to a different note")
        previous_lines = PREVIOUS_STATUS_LINE_PATTERN.findall(content)
        if len(previous_lines) > 1:
            errors.append(f"{relative_path}: duplicate Previous reading status metadata")
        previous = previous_reading_status(content)
        if note_status_match:
            note_status = note_status_match.group(1)
            if note_status == "ARCHIVED":
                if previous_lines and previous not in READING_STATUSES | LEGACY_STATUSES:
                    errors.append(
                        f"{relative_path}: invalid Previous reading status {previous!r}"
                    )
            elif previous_lines and note_status in READING_STATUSES:
                errors.append(
                    f"{relative_path}: Previous reading status is only valid while Status is ARCHIVED"
                )
        source_match = re.search(r"^- Paper[：:]\s*(.+?)\s*$", content, re.MULTILINE)
        identities = _metadata_source_identities(content, relative_path, errors)
        if not source_match:
            errors.append(f"{relative_path}: Paper must use an HTTP(S) source URL")
        else:
            raw_source = source_match.group(1).strip()
            try:
                identities.add(normalize_source(raw_source))
            except ValueError as error:
                errors.append(
                    f"{relative_path}: invalid Paper URL {raw_source!r}: {error}"
                )
        for identity in sorted(identities):
            if identity in sources:
                errors.append(
                    f"{relative_path}: duplicate paper source {identity} "
                    f"(also used by {sources[identity]})"
                )
            else:
                sources[identity] = paper_id

    errors.extend(_citekey_validation_errors(root, set(tracker_rows)))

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
        for line_number, line in enumerate(content.splitlines(), 1):
            if PAPER_ID_IN_TEXT_PATTERN.search(line) and README_DYNAMIC_STATE_PATTERN.search(line):
                errors.append(
                    f"README.md:{line_number}: per-paper status/evidence must only be maintained in papers.md"
                )
    return errors


def previous_reading_status(note_content: str) -> str | None:
    """Return the persisted pre-archive reading status, if one is recorded."""
    match = PREVIOUS_STATUS_VALUE_PATTERN.search(note_content)
    return match.group(1) if match else None


def _set_previous_reading_status(note_content: str, previous_status: str) -> str:
    field = f"- Previous reading status：{previous_status}"
    existing = PREVIOUS_STATUS_LINE_PATTERN.search(note_content)
    if existing:
        return note_content[: existing.start()] + field + note_content[existing.end() :]
    status_line = re.search(r"^- Status[：:].*$", note_content, re.MULTILINE)
    if status_line is None:
        raise ValueError("missing Status metadata")
    after_status = status_line.end()
    if note_content.startswith("\n", after_status):
        return (
            note_content[: after_status + 1]
            + field
            + "\n"
            + note_content[after_status + 1 :]
        )
    return note_content + "\n" + field


def _remove_previous_reading_status(note_content: str) -> str:
    return "".join(
        line
        for line in note_content.splitlines(keepends=True)
        if not PREVIOUS_STATUS_LINE_PATTERN.match(line.rstrip("\r\n"))
    )


def _h2_heading_indexes(lines: list[str]) -> list[int]:
    indexes: list[int] = []
    fence_marker: str | None = None
    for index, line in enumerate(lines):
        fence = re.match(r"(`{3,}|~{3,})", line.lstrip())
        if fence:
            marker = fence.group(1)[0]
            if fence_marker is None:
                fence_marker = marker
            elif fence_marker == marker:
                fence_marker = None
            continue
        if fence_marker is None and re.match(r"^##\s", line):
            indexes.append(index)
    return indexes


def _append_history(note_content: str, entry: str) -> str:
    """Insert a history entry after existing history records, before the next H2."""
    lines = note_content.splitlines(keepends=True)
    h2_indexes = _h2_heading_indexes(lines)
    history_index = next(
        (
            index
            for index in h2_indexes
            if HISTORY_HEADING_PATTERN.match(lines[index].rstrip("\r\n"))
        ),
        None,
    )
    if history_index is None:
        if not note_content:
            separator = ""
        elif note_content.endswith("\n\n"):
            separator = ""
        elif note_content.endswith("\n"):
            separator = "\n"
        else:
            separator = "\n\n"
        return (
            note_content
            + separator
            + "## 6. Reading History (Optional)\n\n"
            + entry
            + "\n"
        )

    next_index = next((index for index in h2_indexes if index > history_index), len(lines))
    insert_at = next_index
    while insert_at > history_index + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    if insert_at == history_index + 1:
        if not lines[history_index].endswith(("\n", "\r")):
            lines[history_index] += "\n"
        lines.insert(history_index + 1, "\n" + entry + "\n")
    else:
        if not lines[insert_at - 1].endswith(("\n", "\r")):
            lines[insert_at - 1] += "\n"
        lines.insert(insert_at, entry + "\n")
    return "".join(lines)


def compatibility_warnings(
    tracker: Path | None = None, root: Path | None = None
) -> list[str]:
    root, tracker = _resolve_paths(root, tracker)
    warnings = []
    for _, cells in table_rows(tracker):
        if len(cells) != 8:
            continue
        if cells[4] in LEGACY_STATUSES or cells[5] in LEGACY_EVIDENCE_LEVELS:
            warnings.append(f"{cells[0]}: legacy {cells[4]} / {cells[5]}; explicit migration required (WORKFLOW.md)")
        if cells[4] != "ARCHIVED":
            continue
        link_match = NOTE_LINK_PATTERN.search(cells[6])
        previous = None
        if link_match:
            note_path = root / link_match.group(1)
            if note_path.is_file():
                previous = previous_reading_status(note_path.read_text(encoding="utf-8"))
        if previous is None:
            warnings.append(
                f"{cells[0]}: ARCHIVED without Previous reading status metadata; "
                "restore requires explicit manual migration (WORKFLOW.md)"
            )
        elif previous in LEGACY_STATUSES:
            warnings.append(
                f"{cells[0]}: legacy Previous reading status {previous}; "
                "restore requires explicit manual migration (WORKFLOW.md)"
            )
    return warnings


def print_validation(root: Path | None = None, tracker: Path | None = None) -> int:
    errors = validate(root, tracker)
    if errors:
        print("Repository validation failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    for warning in compatibility_warnings(tracker=tracker, root=root):
        print(f"Warning: {warning}")
    print(f"Repository validation passed: {len(table_rows(tracker))} papers checked.")
    return 0


def archived_previous_status_counts(
    root: Path | None = None, tracker: Path | None = None
) -> Counter:
    root, tracker = _resolve_paths(root, tracker)
    counts: Counter = Counter()
    for _, cells in table_rows(tracker):
        if len(cells) != 8 or cells[4] != "ARCHIVED":
            continue
        link_match = NOTE_LINK_PATTERN.search(cells[6])
        previous = None
        if link_match:
            note_path = root / link_match.group(1)
            if note_path.is_file():
                previous = previous_reading_status(note_path.read_text(encoding="utf-8"))
        counts[previous or "missing"] += 1
    return counts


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
    print(f"Archived: {status_counts.get('ARCHIVED', 0)}")
    previous_counts = archived_previous_status_counts()
    print(
        "Archived previous reading status: "
        + (", ".join(f"{key}={previous_counts[key]}" for key in sorted(previous_counts)) or "none")
    )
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
    if old_status == "ARCHIVED":
        previous_status = previous_reading_status(note_content)
        if previous_status is None:
            print(
                f"Cannot restore {paper_id}: missing Previous reading status metadata; "
                "manual migration is required after confirming the prior reading progress "
                "(see WORKFLOW.md)."
            )
            return 1
        if previous_status in LEGACY_STATUSES or previous_status not in READING_STATUSES:
            print(
                f"Cannot restore {paper_id}: legacy or invalid Previous reading status "
                f"{previous_status!r}; manual migration is required after confirming the "
                "prior reading progress (see WORKFLOW.md)."
            )
            return 1
        if new_status != previous_status:
            print(
                f"Cannot restore {paper_id} to {new_status}: Previous reading status is "
                f"{previous_status}; restore {previous_status} first and then apply "
                "the normal transition."
            )
            return 1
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

    if new_status == "ARCHIVED":
        updated_note = _set_previous_reading_status(updated_note, old_status)
    elif old_status == "ARCHIVED":
        updated_note = _remove_previous_reading_status(updated_note)

    history = f"- {date.today().isoformat()}：Status {old_status} → {new_status}"
    if reason:
        history += f"；{reason}"
    updated_note = _append_history(updated_note, history)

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
