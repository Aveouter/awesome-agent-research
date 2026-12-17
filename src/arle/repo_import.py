"""Read-only import of the repository catalog into the local ARLE database.

Sources are the human tracker (papers.md), its linked note metadata, the
paper-id -> citekey mapping and references/library.bib.  The repository is
never written: import only builds a derived local cache, while the Git tracker
remains the sole authority for human reading status.

The command validates the repository with its own workflow validator before
any database work, then upserts every parsed record in one immediate
transaction.  New Works are inserted, exact matches are counted unchanged, and
any mismatch or ownership collision is reported as a conflict with a rollback.
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlsplit, urlunsplit

from .catalog import canonical_alias, work_id_for_alias
from .errors import ArleError

WORKFLOW_VALIDATOR = Path(".agents/skills/run-agent-paper-workflow/scripts/workflow.py")

PAPER_ID_PATTERN = re.compile(r"^(?:MA|CL|MC|X|LS|RA)-\d{3}$")
_NOTE_LINK_PATTERN = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_NOTE_ID_PATTERN = re.compile(r"^- ID[：:]\s*(.+?)\s*$", re.MULTILINE)
_PAPER_METADATA_PATTERN = re.compile(r"^- Paper[：:]\s*(.+?)\s*$", re.MULTILINE)
_DOI_METADATA_PATTERN = re.compile(r"^- DOI[：:]\s*(.+?)\s*$", re.MULTILINE)
_ARXIV_METADATA_PATTERN = re.compile(
    r"^- arXiv(?:\s+ID)?[：:]\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE
)
_PREPRINT_METADATA_PATTERN = re.compile(
    r"^- Preprint[：:]\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE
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


@dataclass(frozen=True)
class RepoRecord:
    """One validated paper + citation record ready to import."""

    repo_paper_id: str
    title: str
    year: int
    aliases: tuple[str, ...]  # canonical alias first, remaining sorted
    citekey: str
    bibtex: str


@dataclass(frozen=True)
class RepoImportReport:
    """Classification report for one import call."""

    registered: int
    unchanged: int
    conflicts: int
    applied: bool
    total_works: int
    total_citekeys: int
    conflict_details: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "registered": self.registered,
            "unchanged": self.unchanged,
            "conflicts": self.conflicts,
            "applied": self.applied,
            "total_works": self.total_works,
            "total_citekeys": self.total_citekeys,
        }


class BibTeXParseError(ValueError):
    """Raised when a BibTeX entry cannot be scanned."""


class BibTeXEntry(NamedTuple):
    entry_type: str
    key: str
    fields: dict[str, str]
    line: int = 0
    text: str = ""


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
        raise _bibtex_error(f"expected comma after citekey {key!r}", text, index)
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
                f"expected comma or {closer!r} after field {field_name!r} "
                f"for citekey {key!r}",
                text,
                index,
            )
        index += 1


def parse_bibtex(text: str) -> list[BibTeXEntry]:
    """Parse BibTeX entries, handling nested braces, quoted values and comments.

    Adapted from the repository workflow validator so both readers accept the
    same BibTeX syntax.  Each entry keeps its exact source text for lossless
    citation storage.
    """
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
        entry, end = _parse_bibtex_entry(text, entry_type, opener_index, opener, closer)
        entries.append(
            entry._replace(
                line=_bibtex_line_number(text, opener_index),
                text=text[index:end],
            )
        )
        index = end
    return entries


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
    """Return a canonical identity for a paper source URL or identifier.

    Mirrors the repository workflow validator: arXiv abs/pdf/html URLs and
    bare arXiv ids become ``arxiv:<id>``, DOI URLs/ids become
    ``doi:<lowercase doi>`` and other HTTP(S) URLs keep path and query.
    """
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


def _invalid(message: str) -> ArleError:
    return ArleError("invalid_repo", message)


def _read_text(path: Path, label: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ArleError("repo_unreadable", f"Cannot read {label} ({path}): {exc}") from exc


def _normalize(value: str, context: str) -> str:
    try:
        identity = normalize_source(value)
    except ValueError as exc:
        raise _invalid(f"{context}: invalid source metadata {value!r}: {exc}") from exc
    if not identity.strip():
        raise _invalid(f"{context}: empty source metadata")
    return identity


def _paper_rows(text: str) -> list[tuple[int, list[str]]]:
    rows: list[tuple[int, list[str]]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not cells or cells[0] == "ID" or set(cells[0]) == {"-"}:
            continue
        rows.append((line_number, cells))
    return rows


def _parse_year(venue: str, context: str) -> int:
    match = re.search(r"(?<!\d)(\d{4})(?!\d)", venue)
    if match is None:
        raise _invalid(f"{context}: cannot determine a year from {venue!r}")
    year = int(match.group(1))
    if not 1000 <= year <= 2999:
        raise _invalid(f"{context}: year {year} is outside 1000-2999")
    return year


def _load_citekey_mapping(text: str) -> dict[str, str]:
    duplicates: list[str] = []

    def collect_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                duplicates.append(key)
            result[key] = value
        return result

    try:
        data = json.loads(text, object_pairs_hook=collect_pairs)
    except json.JSONDecodeError as exc:
        raise _invalid(f"references/paper-citekeys.json: invalid JSON: {exc}") from exc
    if duplicates:
        raise _invalid(
            "references/paper-citekeys.json: duplicate paper ID mapping for "
            + ", ".join(sorted(set(duplicates)))
        )
    if not isinstance(data, dict):
        raise _invalid(
            "references/paper-citekeys.json: expected a JSON object mapping paper IDs to citekeys"
        )
    cleaned: dict[str, str] = {}
    for paper_id, citekey in data.items():
        if not isinstance(citekey, str) or not citekey.strip():
            raise _invalid(
                f"references/paper-citekeys.json: invalid citekey for paper ID {paper_id!r}: "
                "expected a non-empty string"
            )
        cleaned[paper_id] = citekey.strip()
    return cleaned


def _note_identities(text: str, relative_path: str) -> set[str]:
    paper = _PAPER_METADATA_PATTERN.search(text)
    if paper is None or not paper.group(1).strip():
        raise _invalid(f"{relative_path}: missing Paper metadata")
    identities = {_normalize(paper.group(1).strip(), f"{relative_path}: Paper metadata")}
    for label, pattern in (
        ("DOI", _DOI_METADATA_PATTERN),
        ("arXiv", _ARXIV_METADATA_PATTERN),
        ("Preprint", _PREPRINT_METADATA_PATTERN),
    ):
        for match in pattern.finditer(text):
            raw_value = match.group(1).strip()
            if not raw_value:
                continue
            identities.add(_normalize(raw_value, f"{relative_path}: {label} metadata"))
    return identities


def validate_repo(repo: str | Path) -> Path:
    """Run the repository's own read-only workflow validator; return its path."""
    path = Path(repo).expanduser()
    try:
        path = path.resolve()
    except OSError as exc:
        raise ArleError("repo_unreadable", f"Cannot resolve repository path {repo}: {exc}") from exc
    if not path.is_dir():
        raise ArleError("repo_unreadable", f"Repository directory not found: {path}")
    validator = path / WORKFLOW_VALIDATOR
    if not validator.is_file():
        raise ArleError(
            "repo_unreadable", f"Repository workflow validator not found: {validator}"
        )
    try:
        completed = subprocess.run(
            [sys.executable, str(validator), "validate"],
            cwd=str(path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ArleError(
            "repo_validation_failed", f"Cannot run repository validation: {exc}"
        ) from exc
    if completed.returncode != 0:
        detail = "\n".join(
            part.strip()
            for part in (completed.stdout, completed.stderr)
            if part and part.strip()
        )
        if len(detail) > 4000:
            detail = detail[:4000] + "..."
        raise ArleError(
            "repo_validation_failed",
            "Repository validation failed: "
            + (detail or f"validator exited with status {completed.returncode}"),
        )
    return path


def load_repo_records(repo: str | Path) -> list[RepoRecord]:
    """Parse and validate the repository sources without writing anything."""
    repo_path = Path(repo)
    if not repo_path.is_dir():
        raise ArleError("repo_unreadable", f"Repository directory not found: {repo_path}")
    tracker_path = repo_path / "papers.md"
    mapping_path = repo_path / "references" / "paper-citekeys.json"
    bibliography_path = repo_path / "references" / "library.bib"
    for path in (tracker_path, mapping_path, bibliography_path):
        if not path.is_file():
            raise ArleError("repo_unreadable", f"Repository file not found: {path}")

    tracker_text = _read_text(tracker_path, "papers.md")
    rows = _paper_rows(tracker_text)
    if not rows:
        raise _invalid("papers.md: no paper rows found")

    seen_ids: set[str] = set()
    prepared: list[tuple[str, str, int, set[str]]] = []
    for line_number, cells in rows:
        context = f"papers.md:{line_number}"
        if len(cells) != 8:
            raise _invalid(f"{context}: expected 8 columns, found {len(cells)}")
        paper_id = cells[0]
        if not PAPER_ID_PATTERN.fullmatch(paper_id):
            raise _invalid(f"{context}: invalid paper ID {paper_id!r}")
        if paper_id in seen_ids:
            raise _invalid(f"{context}: duplicate paper ID {paper_id}")
        seen_ids.add(paper_id)
        title = cells[3].strip()
        if not title:
            raise _invalid(f"{context}: empty paper title")
        year = _parse_year(cells[2], context)
        link_match = _NOTE_LINK_PATTERN.search(cells[6])
        if link_match is None:
            raise _invalid(f"{context}: note column has no Markdown link")
        note_relative = link_match.group(1)
        note_path = (repo_path / note_relative).resolve()
        if not note_path.is_relative_to(repo_path.resolve()):
            raise _invalid(f"{context}: note path leaves the repository: {note_relative!r}")
        if not note_path.is_file():
            raise _invalid(f"{context}: missing note {note_relative!r}")
        note_text = _read_text(note_path, f"note {note_relative}")
        id_match = _NOTE_ID_PATTERN.search(note_text)
        if id_match is None:
            raise _invalid(f"{note_relative}: missing metadata ID")
        if id_match.group(1).strip() != paper_id:
            raise _invalid(
                f"{note_relative}: metadata ID {id_match.group(1).strip()!r} "
                f"does not match tracker ID {paper_id!r}"
            )
        identities = _note_identities(note_text, note_relative)
        prepared.append((paper_id, title, year, identities))

    mapping = _load_citekey_mapping(
        _read_text(mapping_path, "references/paper-citekeys.json")
    )
    missing = sorted(seen_ids - set(mapping))
    if missing:
        raise _invalid(
            "references/paper-citekeys.json: missing mapping for paper ID "
            + ", ".join(missing)
        )
    orphans = sorted(set(mapping) - seen_ids)
    if orphans:
        raise _invalid(
            "references/paper-citekeys.json: orphan paper ID "
            + ", ".join(orphans)
        )
    citekey_owners: dict[str, list[str]] = defaultdict(list)
    for paper_id, citekey in mapping.items():
        citekey_owners[citekey].append(paper_id)
    for citekey, owners in sorted(citekey_owners.items()):
        if len(owners) > 1:
            owners_text = ", ".join(sorted(owners))
            raise _invalid(
                "references/paper-citekeys.json: duplicate citekey "
                f"{citekey!r} mapped to multiple paper IDs: {owners_text}"
            )

    bibliography = _read_text(bibliography_path, "references/library.bib")
    try:
        entries = parse_bibtex(bibliography)
    except BibTeXParseError as exc:
        raise _invalid(f"references/library.bib: malformed BibTeX: {exc}") from exc
    if not entries:
        raise _invalid("references/library.bib: no BibTeX entries found")
    counts: dict[str, int] = defaultdict(int)
    for entry in entries:
        counts[entry.key] += 1
    duplicate_keys = sorted(key for key, count in counts.items() if count > 1)
    if duplicate_keys:
        raise _invalid(
            "references/library.bib: duplicate citekey " + ", ".join(duplicate_keys)
        )
    bibliography_keys = set(counts)
    mapped_keys = set(mapping.values())
    missing_keys = sorted(mapped_keys - bibliography_keys)
    if missing_keys:
        raise _invalid(
            "references/library.bib: missing citekey " + ", ".join(missing_keys)
        )
    orphan_keys = sorted(bibliography_keys - mapped_keys)
    if orphan_keys:
        raise _invalid(
            "references/library.bib: orphan citekey " + ", ".join(orphan_keys)
        )
    entries_by_key = {entry.key: entry for entry in entries}

    records: list[RepoRecord] = []
    alias_owners: dict[str, str] = {}
    for paper_id, title, year, identities in prepared:
        citekey = mapping[paper_id]
        entry = entries_by_key[citekey]
        fields = entry.fields
        aliases = set(identities)
        for field_name in ("url", "doi"):
            raw_value = fields.get(field_name, "").strip()
            if raw_value:
                aliases.add(
                    _normalize(raw_value, f"references/library.bib {citekey!r} {field_name}")
                )
        eprint = fields.get("eprint", "").strip()
        if eprint:
            prefix = (
                fields.get("archiveprefix") or fields.get("eprinttype") or ""
            ).strip().casefold()
            if prefix == "arxiv":
                if eprint.casefold().startswith("arxiv:"):
                    value = eprint
                else:
                    value = "arxiv:" + eprint
                aliases.add(
                    _normalize(value, f"references/library.bib {citekey!r} eprint")
                )
        canonical = sorted(
            {canonical_alias(alias) for alias in aliases if canonical_alias(alias)}
        )
        if not canonical:
            raise _invalid(
                f"{paper_id}: no source identity or alias found in note metadata or bibliography"
            )
        for alias in canonical:
            owner = alias_owners.get(alias)
            if owner is not None:
                raise _invalid(
                    f"alias {alias!r} is claimed by both {owner} and {paper_id}"
                )
            alias_owners[alias] = paper_id
        records.append(
            RepoRecord(
                repo_paper_id=paper_id,
                title=title,
                year=year,
                aliases=tuple(canonical),
                citekey=citekey,
                bibtex=entry.text,
            )
        )
    return records


def _totals(connection: sqlite3.Connection) -> tuple[int, int]:
    works = connection.execute("SELECT COUNT(*) FROM works").fetchone()[0]
    citations = connection.execute("SELECT COUNT(*) FROM work_citations").fetchone()[0]
    return int(works), int(citations)


def _classify(
    connection: sqlite3.Connection, record: RepoRecord
) -> tuple[str, str, list[str]]:
    """Classify one record against the current database state."""
    work_id = work_id_for_alias(record.aliases[0])
    existing = connection.execute(
        "SELECT title, year, repo_paper_id FROM works WHERE work_id = ?", (work_id,)
    ).fetchone()
    if existing is not None:
        reasons: list[str] = []
        if existing[0] != record.title:
            reasons.append(f"title differs from existing work {work_id}")
        if existing[1] != record.year:
            reasons.append(f"year differs from existing work {work_id}")
        if existing[2] != record.repo_paper_id:
            reasons.append(f"repo_paper_id differs from existing work {work_id}")
        existing_aliases = {
            row[0]
            for row in connection.execute(
                "SELECT alias FROM work_aliases WHERE work_id = ?", (work_id,)
            )
        }
        if existing_aliases != set(record.aliases):
            missing = sorted(set(record.aliases) - existing_aliases)
            extra = sorted(existing_aliases - set(record.aliases))
            reasons.append(
                f"alias set differs for work {work_id}: missing={missing!r}, extra={extra!r}"
            )
        citation = connection.execute(
            "SELECT citekey, bibtex FROM work_citations WHERE work_id = ?", (work_id,)
        ).fetchone()
        if citation is None:
            reasons.append(f"work {work_id} has no imported citation association")
        else:
            if citation[0] != record.citekey:
                reasons.append(
                    f"citekey differs for work {work_id}: existing {citation[0]!r}, "
                    f"imported {record.citekey!r}"
                )
            if citation[1] != record.bibtex:
                reasons.append(f"BibTeX entry differs from existing work {work_id}")
        if reasons:
            return work_id, "conflict", reasons
        return work_id, "unchanged", []

    reasons = []
    for alias in record.aliases:
        owner = connection.execute(
            "SELECT work_id FROM work_aliases WHERE alias = ?", (alias,)
        ).fetchone()
        if owner is not None:
            reasons.append(f"alias {alias!r} already belongs to work {owner[0]}")
    owner = connection.execute(
        "SELECT work_id FROM works WHERE repo_paper_id = ?", (record.repo_paper_id,)
    ).fetchone()
    if owner is not None:
        reasons.append(
            f"repo_paper_id {record.repo_paper_id!r} already belongs to work {owner[0]}"
        )
    owner = connection.execute(
        "SELECT work_id FROM work_citations WHERE citekey = ?", (record.citekey,)
    ).fetchone()
    if owner is not None:
        reasons.append(f"citekey {record.citekey!r} already belongs to work {owner[0]}")
    if reasons:
        return work_id, "conflict", reasons
    return work_id, "new", []


def import_repository(
    connection: sqlite3.Connection, records: list[RepoRecord]
) -> RepoImportReport:
    """Insert new Works and associated aliases/citations in one transaction.

    Every record is classified first.  Any conflict rolls the whole batch back
    and reports the classification with ``applied=False``.  Exact matches are
    left untouched (``unchanged``); conflicting records are never merged.
    """
    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise ArleError(
            "database_error", f"Could not start an import transaction: {exc}"
        ) from exc
    registered = unchanged = conflicts = 0
    conflict_details: list[str] = []
    try:
        for record in records:
            work_id, state, reasons = _classify(connection, record)
            if state == "conflict":
                conflicts += 1
                conflict_details.extend(
                    f"{record.repo_paper_id}: {reason}" for reason in reasons
                )
                continue
            if state == "unchanged":
                unchanged += 1
                continue
            connection.execute(
                "INSERT INTO works (work_id, title, year, repo_paper_id) VALUES (?, ?, ?, ?)",
                (work_id, record.title, record.year, record.repo_paper_id),
            )
            for index, alias in enumerate(record.aliases):
                connection.execute(
                    "INSERT INTO work_aliases (alias, work_id, is_canonical) VALUES (?, ?, ?)",
                    (alias, work_id, 1 if index == 0 else 0),
                )
            connection.execute(
                "INSERT INTO work_citations (work_id, citekey, bibtex) VALUES (?, ?, ?)",
                (work_id, record.citekey, record.bibtex),
            )
            registered += 1
        if conflicts:
            connection.rollback()
            total_works, total_citekeys = _totals(connection)
            if not conflict_details:
                conflict_details.append(f"{conflicts} conflicting record(s)")
            return RepoImportReport(
                registered=registered,
                unchanged=unchanged,
                conflicts=conflicts,
                applied=False,
                total_works=total_works,
                total_citekeys=total_citekeys,
                conflict_details=tuple(conflict_details),
            )
        total_works, total_citekeys = _totals(connection)
        connection.commit()
    except ArleError:
        connection.rollback()
        raise
    except sqlite3.Error as exc:
        connection.rollback()
        raise ArleError("database_error", f"Repository import failed: {exc}") from exc
    except Exception:
        connection.rollback()
        raise
    return RepoImportReport(
        registered=registered,
        unchanged=unchanged,
        conflicts=0,
        applied=True,
        total_works=total_works,
        total_citekeys=total_citekeys,
    )
