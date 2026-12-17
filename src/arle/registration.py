"""Generate, validate and apply idempotent Register change proposals (T09).

The registration command is deliberately repository-first: it reads a candidate
JSON file, validates the tracked papers/notes/citations/inbox, proposes the next
unused paper ID and only writes to an explicitly named repository when the
caller passes --apply together with the content revision printed by dry-run.
"""""
from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence
from urllib.parse import urlsplit

from .catalog import canonical_alias, work_id_for_alias
from .errors import ArleError
from .repo_import import (
    PAPER_ID_PATTERN,
    RepoRecord,
    load_repo_records,
    normalize_source,
    validate_repo,
)

PAPER_FAMILIES = ("MA", "CL", "MC", "X", "LS", "RA")

FAMILY_DIRECTIONS = {
    "MA": "多 Agent",
    "CL": "持续学习",
    "MC": "元认知",
    "X": "跨方向",
    "LS": "大小模型协同",
    "RA": "RSI 与 Auto Research",
}

FAMILY_NOTE_DIRECTORIES = {
    "MA": "multi-agent",
    "CL": "continual-learning",
    "MC": "metacognition",
    "X": "cross-cutting",
    "LS": "large-small-colearning",
    "RA": "rsi-auto-research",
}

REVISION_SCHEME = "arle-register-sha256-v1"
REVISION_FILES = (
    "papers.md",
    "inbox.md",
    "references/library.bib",
    "references/paper-citekeys.json",
    "templates/paper-note.md",
    ".agents/skills/run-agent-paper-workflow/scripts/workflow.py",
)

_PAPER_ID_RE = re.compile(r"^(MA|CL|MC|X|LS|RA)-(\d{3})$")
_NOTE_ID_RE = re.compile(r"^- ID[：:]\s*(\S+)", re.MULTILINE)
_OPENALEX_METADATA_RE = re.compile(
    r"^- OpenAlex(?:\s+ID)?[：:]\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE
)
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_URL_TEXT_RE = re.compile(r"https?://[^\s|)]+")
_BIBTEX_TEXT_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "_": r"\_",
    "$": r"\$",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


@dataclass(frozen=True)
class Candidate:
    """One validated candidate ready for alias dedupe and allocation."""

    title: str
    year: int
    authors: tuple[str, ...] = ()
    venue: str | None = None
    version: str | None = None
    doi: str | None = None
    arxiv: str | None = None
    openalex: str | None = None
    openalex_display: str | None = None
    paper_url: str = ""
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Registration:
    paper_id: str
    title: str
    year: int
    aliases: tuple[str, ...]
    work_id: str
    note_path: str
    citekey: str

    def to_dict(self) -> dict[str, object]:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "year": self.year,
            "aliases": list(self.aliases),
            "work_id": self.work_id,
            "note_path": self.note_path,
            "citekey": self.citekey,
        }


@dataclass(frozen=True)
class AlreadyRegistered:
    paper_id: str
    title: str
    citekey: str
    matched_aliases: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "citekey": self.citekey,
            "matched_aliases": list(self.matched_aliases),
        }


@dataclass
class RegistrationProposal:
    family: str
    revision: str
    registrations: list[Registration] = field(default_factory=list)
    already_registered: list[AlreadyRegistered] = field(default_factory=list)
    inbox_updates: list[dict[str, object]] = field(default_factory=list)
    changes: dict[str, str] = field(default_factory=dict)
    patch: str = ""

    def to_data(self, *, applied: bool) -> dict[str, object]:
        return {
            "mode": "apply" if applied else "dry-run",
            "applied": applied,
            "family": self.family,
            "revision": self.revision,
            "registrations": [item.to_dict() for item in self.registrations],
            "already_registered": [item.to_dict() for item in self.already_registered],
            "inbox_updates": list(self.inbox_updates),
            "changed_files": sorted(self.changes),
            "patch": self.patch,
            "validation": "passed",
        }


def _invalid_candidate(index: int, message: str) -> ArleError:
    return ArleError("invalid_candidate", f"candidate[{index}]: {message}")


def _clean_text(value: object, index: int, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _invalid_candidate(index, f"{field} must be a non-empty string")
    return " ".join(value.split())


def _optional_text(raw: dict[str, Any], index: int, field: str) -> str | None:
    value = raw.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid_candidate(index, f"{field} must be a string or null")
    value = " ".join(value.split())
    return value or None


def _source_identity(value: object, index: int, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _invalid_candidate(index, f"{field} must be a non-empty source string")
    try:
        identity = normalize_source(value)
    except ValueError as exc:
        raise _invalid_candidate(index, f"invalid {field} {value!r}: {exc}") from exc
    identity = canonical_alias(identity)
    if not identity:
        raise _invalid_candidate(index, f"{field} produced an empty source identity")
    if any(ch in "\\{}\x00" for ch in identity) or any(
        ch.isspace() for ch in identity
    ):
        raise _invalid_candidate(
            index, f"{field} contains characters unsafe for BibTeX/metadata: {value!r}"
        )
    return identity


def _url_for_identity(identity: str) -> str:
    if identity.startswith("doi:"):
        return "https://doi.org/" + identity[4:]
    if identity.startswith("arxiv:"):
        return "https://arxiv.org/abs/" + identity[6:]
    if identity.startswith(("http://", "https://")):
        return identity
    raise ValueError(f"cannot express identity as a source URL: {identity!r}")


def _normalise_openalex(value: str) -> tuple[str, str] | None:
    """Return (canonical lowercase id, W-prefixed display id) or None."""
    text = value.strip()
    if not text:
        return None
    low = text.casefold()
    if low.startswith("openalex:"):
        text = text.split(":", 1)[1].strip()
    elif low.startswith(("http://", "https://")):
        try:
            host = (urlsplit(text).hostname or "").lower()
        except ValueError:
            return None
        if host not in {"openalex.org", "www.openalex.org"}:
            return None
        text = urlsplit(text).path.rstrip("/").rsplit("/", 1)[-1]
    match = re.fullmatch(r"[Ww]?(\d+)", text)
    if match is None:
        return None
    digits = match.group(1)
    return "w" + digits, "W" + digits


def _parse_candidate(index: int, raw: object) -> Candidate:
    if not isinstance(raw, dict):
        raise _invalid_candidate(index, "candidate must be a JSON object")
    title = _clean_text(raw.get("title"), index, "title")
    if "|" in title or "](" in title:
        raise _invalid_candidate(
            index, "title contains Markdown table/link syntax and cannot be written safely"
        )
    year = raw.get("year")
    if year is None:
        raise _invalid_candidate(
            index, "missing required integer year; refusing to guess from title or venue"
        )
    if isinstance(year, bool) or not isinstance(year, int) or not 1000 <= year <= 2999:
        raise _invalid_candidate(index, "year must be an integer between 1000 and 2999")

    authors: tuple[str, ...] = ()
    raw_authors = raw.get("authors")
    if raw_authors is not None:
        if isinstance(raw_authors, str):
            parts: list[object] = [raw_authors]
        elif isinstance(raw_authors, list):
            parts = raw_authors
        else:
            raise _invalid_candidate(index, "authors must be a string, a list, or null")
        cleaned: list[str] = []
        for part in parts:
            if not isinstance(part, str) or not part.strip():
                raise _invalid_candidate(index, "authors entries must be non-empty strings")
            text = " ".join(part.split())
            if "](" in text:
                raise _invalid_candidate(index, "authors contain Markdown link syntax")
            cleaned.append(text)
        authors = tuple(cleaned)
    venue = _optional_text(raw, index, "venue")
    if venue is not None and ("|" in venue or "](" in venue):
        raise _invalid_candidate(index, "venue contains Markdown table/link syntax")
    version = _optional_text(raw, index, "version")
    if version is not None and "](" in version:
        raise _invalid_candidate(index, "version contains Markdown link syntax")

    identities: set[str] = set()
    dois: set[str] = set()
    arxivs: set[str] = set()

    if raw.get("doi") is not None:
        identity = _source_identity(raw["doi"], index, "doi")
        if not identity.startswith("doi:"):
            raise _invalid_candidate(index, "doi must be a DOI or a DOI URL")
        identities.add(identity)
        dois.add(identity[4:])

    for field_name in ("arxiv", "arxiv_id"):
        if raw.get(field_name) is not None:
            identity = _source_identity(raw[field_name], index, field_name)
            if not identity.startswith("arxiv:"):
                raise _invalid_candidate(index, f"{field_name} must be an arXiv id or URL")
            identities.add(identity)
            arxivs.add(identity[6:])

    chosen_identity: str | None = None
    for field_name in ("paper_url", "url", "oa_url"):
        if raw.get(field_name) is None:
            continue
        identity = _source_identity(raw[field_name], index, field_name)
        identities.add(identity)
        if identity.startswith("doi:"):
            dois.add(identity[4:])
        elif identity.startswith("arxiv:"):
            arxivs.add(identity[6:])
        if chosen_identity is None:
            chosen_identity = identity

    raw_openalex = raw.get("openalex_id")
    if raw_openalex is None and str(raw.get("source", "")).strip().casefold() == "openalex":
        raw_openalex = raw.get("source_id")
    openalex: str | None = None
    openalex_display: str | None = None
    if raw_openalex is not None:
        if not isinstance(raw_openalex, str) or not raw_openalex.strip():
            raise _invalid_candidate(index, "openalex_id must be a non-empty string")
        parsed_openalex = _normalise_openalex(raw_openalex)
        if parsed_openalex is None:
            raise _invalid_candidate(index, f"invalid OpenAlex id: {raw_openalex!r}")
        openalex, openalex_display = parsed_openalex
        identities.add("openalex:" + openalex)

    if len(dois) > 1:
        raise _invalid_candidate(
            index, "conflicting DOI identities in one candidate; refusing to choose one"
        )
    if len(arxivs) > 1:
        raise _invalid_candidate(
            index, "conflicting arXiv identities in one candidate; refusing to choose one"
        )
    if not identities:
        raise _invalid_candidate(
            index,
            "missing source identity (doi, arxiv, openalex_id or URL); refusing to guess",
        )

    if chosen_identity is None:
        if dois:
            chosen_identity = "doi:" + sorted(dois)[0]
        elif arxivs:
            chosen_identity = "arxiv:" + sorted(arxivs)[0]
        elif openalex_display is not None:
            chosen_identity = None
        else:
            chosen_identity = sorted(
                alias for alias in identities if alias.startswith(("http://", "https://"))
            )[0]
    if chosen_identity is None:
        assert openalex_display is not None
        paper_url = "https://openalex.org/" + openalex_display
    else:
        try:
            paper_url = _url_for_identity(chosen_identity)
        except ValueError as exc:
            raise _invalid_candidate(index, str(exc)) from exc
    paper_url_identity = canonical_alias(_source_identity(paper_url, index, "paper_url"))
    identities.add(paper_url_identity)

    return Candidate(
        title=title,
        year=year,
        authors=authors,
        venue=venue,
        version=version,
        doi=sorted(dois)[0] if dois else None,
        arxiv=sorted(arxivs)[0] if arxivs else None,
        openalex=openalex,
        openalex_display=openalex_display,
        paper_url=paper_url,
        aliases=tuple(sorted(identities)),
    )


def _candidate_items(payload: object) -> list[object]:
    if isinstance(payload, dict):
        if "schema_version" in payload and payload.get("schema_version") != "1.0":
            raise ArleError("invalid_candidate", "candidate schema_version must be \"1.0\"")
        if "data" in payload and (
            "schema_version" in payload or "errors" in payload or "warnings" in payload
        ):
            if payload.get("errors"):
                raise ArleError(
                    "invalid_candidate", "candidate envelope contains errors; refusing it"
                )
            payload = payload.get("data")
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        candidates = payload.get("candidates")
        if isinstance(candidates, list):
            return candidates
        if "title" in payload:
            return [payload]
    raise ArleError(
        "invalid_candidate",
        "expected a candidate object, a JSON array, or an object with a candidates array",
    )


def parse_candidates(payload: object) -> list[Candidate]:
    items = _candidate_items(payload)
    if not items:
        raise ArleError("invalid_candidate", "candidate list is empty")
    return [_parse_candidate(index, raw) for index, raw in enumerate(items)]


def load_candidates(path: str | Path) -> list[Candidate]:
    candidate_path = Path(path).expanduser()
    try:
        text = candidate_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ArleError(
            "candidate_unreadable", f"Cannot read candidate JSON {candidate_path}: {exc}"
        ) from exc
    try:
        payload = json.loads(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise ArleError("invalid_candidate", f"Candidate file is not valid JSON: {exc}") from exc
    return parse_candidates(payload)


def _read_repo_text(repo: Path, relative: str) -> str:
    path = repo / relative
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ArleError("repo_unreadable", f"Cannot read repository file {path}: {exc}") from exc


def _revision_paths(repo: Path) -> list[tuple[str, Path]]:
    entries: list[tuple[str, Path]] = []
    for relative in REVISION_FILES:
        path = repo / relative
        if not path.is_file():
            raise ArleError("repo_unreadable", f"Repository file not found: {path}")
        entries.append((relative, path))
    notes = repo / "notes"
    if notes.is_dir():
        for path in sorted(notes.rglob("*.md")):
            if path.is_file():
                entries.append((path.relative_to(repo).as_posix(), path))
    entries.sort(key=lambda item: item[0])
    return entries


def repository_revision(repo: str | Path) -> str:
    """SHA-256 content snapshot of every input the proposal depends on."""
    root = Path(repo).expanduser().resolve()
    digest = hashlib.sha256()
    digest.update(REVISION_SCHEME.encode("utf-8"))
    for relative, path in _revision_paths(root):
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ArleError("repo_unreadable", f"Cannot read {path}: {exc}") from exc
        digest.update(b"\0")
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(data).hexdigest().encode("ascii"))
    return digest.hexdigest()


def _group_candidate_indices(candidates: Sequence[Candidate]) -> list[list[int]]:
    parent = list(range(len(candidates)))

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    first_owner: dict[str, int] = {}
    for index, candidate in enumerate(candidates):
        for alias in candidate.aliases:
            if alias in first_owner:
                union(index, first_owner[alias])
            else:
                first_owner[alias] = index
    grouped: dict[int, list[int]] = {}
    for index in range(len(candidates)):
        grouped.setdefault(find(index), []).append(index)
    return sorted(grouped.values(), key=lambda group: group[0])


def _note_openalex_aliases(repo: Path) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    notes = repo / "notes"
    if not notes.is_dir():
        return pairs
    for note in sorted(notes.rglob("*.md")):
        text = _read_repo_text(repo, note.relative_to(repo).as_posix())
        id_match = _NOTE_ID_RE.search(text)
        if id_match is None:
            continue
        for value in _OPENALEX_METADATA_RE.findall(text):
            parsed = _normalise_openalex(value)
            if parsed is not None:
                pairs.add(("openalex:" + parsed[0], id_match.group(1)))
    return pairs


def _existing_alias_owners(repo: Path, records: Sequence[RepoRecord]) -> dict[str, str]:
    owners: dict[str, str] = {}
    for record in records:
        for alias in record.aliases:
            key = canonical_alias(alias)
            previous = owners.get(key)
            if previous is not None and previous != record.repo_paper_id:
                raise ArleError(
                    "registration_conflict",
                    f"alias {key!r} belongs to both {previous} and {record.repo_paper_id}",
                )
            owners[key] = record.repo_paper_id
    for alias, paper_id in _note_openalex_aliases(repo):
        previous = owners.get(alias)
        if previous is not None and previous != paper_id:
            raise ArleError(
                "registration_conflict",
                f"OpenAlex alias {alias!r} belongs to both {previous} and {paper_id}",
            )
        owners[alias] = paper_id
    return owners


def _history_ids(repo: Path) -> set[str]:
    """IDs visible in tracker history on this checkout's current HEAD."""
    if not (repo / ".git").exists():
        return set()
    try:
        completed = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "log",
                "--no-color",
                "--format=",
                "-U0",
                "HEAD",
                "--",
                "papers.md",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ArleError(
            "repo_history_unreadable", f"Cannot read tracker history with git: {exc}"
        ) from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise ArleError(
            "repo_history_unreadable",
            "Cannot read tracker history with git: " + (detail or "git log failed"),
        )
    ids: set[str] = set()
    for line in completed.stdout.splitlines():
        if line.startswith(("+++", "---")) or not line.startswith(("+", "-")):
            continue
        content = line[1:]
        if not content.startswith("|"):
            continue
        cells = [cell.strip() for cell in content.strip("|").split("|")]
        if cells and _PAPER_ID_RE.fullmatch(cells[0]):
            ids.add(cells[0])
    return ids


def _allocated_ids(repo: Path, records: Sequence[RepoRecord]) -> set[str]:
    ids = {record.repo_paper_id for record in records}
    try:
        mapping = json.loads(_read_repo_text(repo, "references/paper-citekeys.json"))
        if isinstance(mapping, dict):
            ids.update(key for key in mapping if isinstance(key, str))
    except ValueError:
        pass
    notes = repo / "notes"
    if notes.is_dir():
        for note in notes.rglob("*.md"):
            match = _NOTE_ID_RE.search(_read_repo_text(repo, note.relative_to(repo).as_posix()))
            if match is not None:
                ids.add(match.group(1))
    ids.update(_history_ids(repo))
    return ids


def _next_family_number(ids: Iterable[str], family: str) -> int:
    highest = 0
    for paper_id in ids:
        match = _PAPER_ID_RE.fullmatch(paper_id)
        if match is not None and match.group(1) == family:
            highest = max(highest, int(match.group(2)))
    return highest + 1


def _title_key(title: str) -> str:
    return re.sub(r"[^\w]", "", title.casefold())


def _unique_citekey(paper_id: str, taken: set[str]) -> str:
    base = "arle-" + paper_id.lower()
    candidate = base
    suffix = 2
    while candidate in taken:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _escape_bibtex_text(value: str) -> str:
    text = " ".join(value.split())
    return "".join(_BIBTEX_TEXT_ESCAPES.get(ch, ch) for ch in text)


def _note_year_venue(candidate: Candidate) -> str:
    if candidate.venue:
        return f"{candidate.year}，{candidate.venue}"
    return str(candidate.year)


def _tracker_year_venue(candidate: Candidate) -> str:
    if not candidate.venue:
        return str(candidate.year)
    if re.search(rf"(?<!\d){candidate.year}(?!\d)", candidate.venue):
        return candidate.venue
    return f"{candidate.venue} {candidate.year}"


def _render_tracker_row(registration: Registration, candidate: Candidate) -> str:
    direction = FAMILY_DIRECTIONS[registration.paper_id.split("-", 1)[0]]
    return (
        f"| {registration.paper_id} | {direction} | {_tracker_year_venue(candidate)} | "
        f"{registration.title} | TO_READ | abstract-only | "
        f"[导读]({registration.note_path}) | 待阅读 |"
    )


def _fill_note(template: str, registration: Registration, group: Sequence[Candidate]) -> str:
    primary = group[0]
    dois = sorted({candidate.doi for candidate in group if candidate.doi})
    arxivs = sorted({candidate.arxiv for candidate in group if candidate.arxiv})
    openalex_display = sorted(
        {
            candidate.openalex_display
            for candidate in group
            if candidate.openalex_display is not None
        }
    )
    values = {
        "ID": registration.paper_id,
        "Authors": ", ".join(primary.authors),
        "Year / Venue": _note_year_venue(primary),
        "Paper": primary.paper_url,
        "Version": primary.version or "",
        "Status": "TO_READ",
        "Evidence level": "abstract-only",
    }
    lines = template.splitlines(keepends=True)
    output: list[str] = []
    heading_done = False
    for line in lines:
        bare = line.rstrip("\r\n")
        ending = line[len(bare) :]
        if not heading_done and bare.startswith("# ") and not bare.startswith("## "):
            output.append("# " + registration.title + (ending or "\n"))
            heading_done = True
            continue
        matched = False
        for key, value in values.items():
            if re.match(r"^- " + re.escape(key) + r"[：:]", bare):
                eol = ending or "\n"
                output.append(f"- {key}：{value}{eol}")
                if key == "Paper":
                    for doi in dois:
                        output.append(f"- DOI：{doi}{eol}")
                    for arxiv in arxivs:
                        output.append(f"- arXiv：{arxiv}{eol}")
                    for display in openalex_display:
                        output.append(f"- OpenAlex：{display}{eol}")
                matched = True
                break
        if not matched:
            output.append(line)
    if not heading_done:
        output.insert(0, "# " + registration.title + "\n\n")
    return "".join(output)


def _render_bibtex(registration: Registration, group: Sequence[Candidate]) -> str:
    primary = group[0]
    dois = sorted({candidate.doi for candidate in group if candidate.doi})
    arxivs = sorted({candidate.arxiv for candidate in group if candidate.arxiv})
    fields: list[tuple[str, str]] = [
        ("title", _escape_bibtex_text(registration.title)),
        ("year", str(registration.year)),
    ]
    if primary.authors:
        fields.append(("author", " and ".join(_escape_bibtex_text(a) for a in primary.authors)))
    if arxivs:
        fields.append(("eprint", arxivs[0]))
        fields.append(("archivePrefix", "arXiv"))
    if dois:
        fields.append(("doi", dois[0]))
    fields.append(("url", primary.paper_url))
    body = ",\n".join(f"  {name} = {{{value}}}" for name, value in fields)
    return f"@misc{{{registration.citekey},\n{body}\n}}"


def _append_tracker_rows(text: str, rows: Sequence[str]) -> str:
    lines = text.splitlines(keepends=True)
    header_index: int | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if cells and cells[0] == "ID" and "方向" in cells:
            header_index = index
            break
    if header_index is None:
        raise ArleError("invalid_repo", "papers.md: tracker table header not found")
    end = header_index + 1
    while end < len(lines) and lines[end].lstrip().startswith("|"):
        end += 1
    newline = "\r\n" if "\r\n" in text else "\n"
    prefix = "".join(lines[:end])
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += newline
    block = "".join(row + newline for row in rows)
    return prefix + block + "".join(lines[end:])


def _append_bibtex(text: str, entries: Sequence[str]) -> str:
    if not entries:
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    body = "\n\n".join(entries).replace("\n", newline)
    return text.rstrip("\r\n") + newline + newline + body + newline


def _add_citekey_mapping(text: str, assignments: Sequence[tuple[str, str]]) -> str:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ArleError("invalid_repo", f"references/paper-citekeys.json is invalid: {exc}") from exc
    if not isinstance(data, dict):
        raise ArleError("invalid_repo", "references/paper-citekeys.json must be a JSON object")
    for paper_id, citekey in assignments:
        data[paper_id] = citekey
    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if "\r\n" in text:
        rendered = rendered.replace("\n", "\r\n")
    return rendered


def _inbox_link_identities(cell: str) -> list[str]:
    links = _MARKDOWN_LINK_RE.findall(cell)
    if not links:
        links = _URL_TEXT_RE.findall(cell)
    identities: list[str] = []
    for link in links:
        try:
            identity = canonical_alias(normalize_source(link.strip()))
        except ValueError:
            continue
        if identity:
            identities.append(identity)
    return identities


def _inbox_updates(
    text: str, decisions: Sequence[tuple[set[str], str]]
) -> tuple[str, list[dict[str, object]]]:
    alias_owner: dict[str, str] = {}
    for aliases, paper_id in decisions:
        for alias in aliases:
            previous = alias_owner.get(alias)
            if previous is not None and previous != paper_id:
                raise ArleError(
                    "registration_conflict",
                    f"inbox alias {alias!r} matches two registrations: {previous}, {paper_id}",
                )
            alias_owner[alias] = paper_id
    lines = text.splitlines(keepends=True)
    updates: list[dict[str, object]] = []
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped.startswith("|"):
            continue
        bare = line.rstrip("\r\n")
        cells = [cell.strip() for cell in bare.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        if cells[0] == "日期" or set(cells[0]) <= set("-: "):
            continue
        matched: set[str] = set()
        for identity in _inbox_link_identities(cells[1]):
            if identity in alias_owner:
                matched.add(alias_owner[identity])
        if not matched:
            continue
        if len(matched) > 1:
            raise ArleError(
                "registration_conflict",
                f"inbox.md line {index + 1} matches multiple paper IDs: {sorted(matched)!r}",
            )
        paper_id = next(iter(matched))
        disposition = f"已登记为 {paper_id}"
        if cells[-1] == disposition:
            continue
        ending = line[len(bare) :]
        lines[index] = "| " + " | ".join(cells[:-1] + [disposition]) + " |" + ending
        updates.append({"line": index + 1, "paper_id": paper_id})
    return "".join(lines), updates


def _unified_diff(repo: Path, changes: dict[str, str]) -> str:
    patches: list[str] = []
    for relative in sorted(changes):
        old_path = repo / relative
        old_text = old_path.read_bytes().decode("utf-8") if old_path.is_file() else ""
        old_lines = old_text.splitlines(keepends=True)
        new_lines = changes[relative].splitlines(keepends=True)
        fromfile = f"a/{relative}" if old_path.is_file() else "/dev/null"
        patches.append(
            "".join(
                difflib.unified_diff(
                    old_lines, new_lines, fromfile=fromfile, tofile=f"b/{relative}"
                )
            )
        )
    return "".join(patches)


def build_proposal(
    repo: str | Path, candidates: Sequence[Candidate], family: str
) -> RegistrationProposal:
    """Validate the repository and build all changes without writing the repo."""
    if family not in PAPER_FAMILIES:
        raise ArleError("usage_error", f"family must be one of {PAPER_FAMILIES}")
    if not candidates:
        raise ArleError("invalid_candidate", "candidate list is empty")
    repo_path = Path(repo).expanduser().resolve()
    validate_repo(repo_path)
    revision = repository_revision(repo_path)
    records = load_repo_records(repo_path)
    records_by_id = {record.repo_paper_id: record for record in records}
    owners = _existing_alias_owners(repo_path, records)
    known_ids = _allocated_ids(repo_path, records)
    next_number = _next_family_number(known_ids, family)
    taken_citekeys = {record.citekey for record in records}
    title_owners = {_title_key(record.title): record.repo_paper_id for record in records}

    papers_text = _read_repo_text(repo_path, "papers.md")
    inbox_text = _read_repo_text(repo_path, "inbox.md")
    bib_text = _read_repo_text(repo_path, "references/library.bib")
    mapping_text = _read_repo_text(repo_path, "references/paper-citekeys.json")
    template = _read_repo_text(repo_path, "templates/paper-note.md")

    new_plans: list[tuple[Registration, tuple[Candidate, ...]]] = []
    already_registered: list[AlreadyRegistered] = []
    decisions: list[tuple[set[str], str]] = []

    for group_indices in _group_candidate_indices(candidates):
        group = tuple(candidates[index] for index in group_indices)
        candidate_aliases: set[str] = set()
        for candidate in group:
            candidate_aliases.update(candidate.aliases)
        matched_ids = {
            owners[alias] for alias in candidate_aliases if alias in owners
        }
        if matched_ids:
            if len(matched_ids) > 1:
                raise ArleError(
                    "registration_conflict",
                    "candidate aliases match multiple existing papers: "
                    + ", ".join(sorted(matched_ids)),
                )
            paper_id = next(iter(matched_ids))
            record = records_by_id[paper_id]
            already_registered.append(
                AlreadyRegistered(
                    paper_id=paper_id,
                    title=record.title,
                    citekey=record.citekey,
                    matched_aliases=tuple(
                        sorted(
                            alias
                            for alias in candidate_aliases
                            if owners.get(alias) == paper_id
                        )
                    ),
                )
            )
            decisions.append((candidate_aliases, paper_id))
            continue

        primary = group[0]
        for candidate in group[1:]:
            if candidate.title != primary.title:
                raise ArleError(
                    "registration_conflict",
                    "candidates sharing an alias disagree on title: "
                    f"{primary.title!r} vs {candidate.title!r}",
                )
            if candidate.year != primary.year:
                raise ArleError(
                    "registration_conflict",
                    "candidates sharing an alias disagree on year: "
                    f"{primary.year} vs {candidate.year}",
                )

        title_key = _title_key(primary.title)
        if title_key in title_owners:
            raise ArleError(
                "registration_conflict",
                f"candidate title duplicates existing paper {title_owners[title_key]}: "
                f"{primary.title!r}",
            )
        if title_key in {_title_key(item.title) for item, _ in new_plans}:
            raise ArleError(
                "registration_conflict",
                f"two new candidates would duplicate the title {primary.title!r}",
            )

        persisted_aliases: set[str] = set()
        for candidate in group:
            if candidate.doi:
                persisted_aliases.add("doi:" + candidate.doi)
            if candidate.arxiv:
                persisted_aliases.add("arxiv:" + candidate.arxiv)
            if candidate.openalex:
                persisted_aliases.add("openalex:" + candidate.openalex)
        persisted_aliases.add(canonical_alias(normalize_source(primary.paper_url)))
        aliases = tuple(sorted(persisted_aliases))

        if next_number > 999:
            raise ArleError("id_exhausted", f"No unused {family} paper ID remains below 1000")
        paper_id = f"{family}-{next_number:03d}"
        next_number += 1
        citekey = _unique_citekey(paper_id, taken_citekeys)
        taken_citekeys.add(citekey)
        note_path = f"notes/{FAMILY_NOTE_DIRECTORIES[family]}/{citekey}.md"
        if (repo_path / note_path).exists():
            raise ArleError(
                "registration_conflict", f"proposed note path already exists: {note_path}",
            )
        registration = Registration(
            paper_id=paper_id,
            title=primary.title,
            year=primary.year,
            aliases=aliases,
            work_id=work_id_for_alias(aliases[0]),
            note_path=note_path,
            citekey=citekey,
        )
        new_plans.append((registration, group))
        decisions.append((candidate_aliases, paper_id))

    changes: dict[str, str] = {}
    if new_plans:
        rows = [_render_tracker_row(reg, group[0]) for reg, group in new_plans]
        new_papers = _append_tracker_rows(papers_text, rows)
        if new_papers != papers_text:
            changes["papers.md"] = new_papers
        entries = [_render_bibtex(reg, group) for reg, group in new_plans]
        new_bib = _append_bibtex(bib_text, entries)
        if new_bib != bib_text:
            changes["references/library.bib"] = new_bib
        assignments = [(reg.paper_id, reg.citekey) for reg, _ in new_plans]
        new_mapping = _add_citekey_mapping(mapping_text, assignments)
        if new_mapping != mapping_text:
            changes["references/paper-citekeys.json"] = new_mapping
        for reg, group in new_plans:
            changes[reg.note_path] = _fill_note(template, reg, group)

    new_inbox, inbox_updates = _inbox_updates(inbox_text, decisions)
    if new_inbox != inbox_text:
        changes["inbox.md"] = new_inbox

    proposal = RegistrationProposal(
        family=family,
        revision=revision,
        registrations=[reg for reg, _ in new_plans],
        already_registered=already_registered,
        inbox_updates=inbox_updates,
        changes=changes,
    )
    proposal.patch = _unified_diff(repo_path, changes)
    return proposal


@contextlib.contextmanager
def _temporary_directory(prefix: str) -> Iterator[Path]:
    path = Path(tempfile.gettempdir()) / (prefix + uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def validate_proposal(repo: str | Path, proposal: RegistrationProposal) -> None:
    """Prevalidate the proposed file state in a throwaway copy of the repo."""
    if not proposal.changes:
        return
    source = Path(repo).expanduser().resolve()
    with _temporary_directory("arle-t09-stage-") as staging_root:
        staged = staging_root / "repo"
        try:
            shutil.copytree(
                source,
                staged,
                ignore=shutil.ignore_patterns(".git"),
                symlinks=True,
            )
            for relative, text in proposal.changes.items():
                target = staged / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(text.encode("utf-8"))
        except OSError as exc:
            raise ArleError(
                "repo_unreadable", f"Cannot stage registration proposal for validation: {exc}"
            ) from exc
        try:
            validate_repo(staged)
        except ArleError as exc:
            raise ArleError(
                exc.code, "Proposed registration failed repository validation: " + exc.message
            ) from exc


def apply_proposal(
    repo: str | Path, proposal: RegistrationProposal, expected_revision: str
) -> None:
    """Publish the validated proposal with rollback on any replace/validate error."""
    repo_path = Path(repo).expanduser().resolve()
    if expected_revision != proposal.revision:
        raise ArleError(
            "revision_mismatch",
            f"expected revision {expected_revision!r} does not match the proposal "
            f"revision {proposal.revision!r}; re-run --dry-run",
        )
    current = repository_revision(repo_path)
    if current != expected_revision:
        raise ArleError(
            "revision_mismatch",
            f"expected revision {expected_revision!r} does not match the current "
            f"repository revision {current!r}; re-run --dry-run",
        )
    if not proposal.changes:
        return

    originals: dict[str, bytes | None] = {}
    for relative in proposal.changes:
        target = repo_path / relative
        originals[relative] = target.read_bytes() if target.is_file() else None
    temp_paths: dict[str, Path] = {}
    published: list[str] = []
    created_dirs: list[Path] = []
    try:
        for relative, text in proposal.changes.items():
            target = repo_path / relative
            parent = target.parent
            if not parent.exists():
                parent.mkdir(parents=True)
                created_dirs.append(parent)
            temp = target.with_name(target.name + ".arle-register-" + uuid.uuid4().hex + ".tmp")
            temp.write_bytes(text.encode("utf-8"))
            temp_paths[relative] = temp
        if repository_revision(repo_path) != expected_revision:
            raise ArleError(
                "revision_mismatch",
                "repository changed while the registration proposal was being prepared; "
                "re-run --dry-run",
            )
        for relative in sorted(proposal.changes):
            os.replace(temp_paths[relative], repo_path / relative)
            temp_paths.pop(relative, None)
            published.append(relative)
        validate_repo(repo_path)
    except Exception as exc:
        for temp in temp_paths.values():
            with contextlib.suppress(OSError):
                temp.unlink()
        rollback_errors: list[str] = []
        for relative in reversed(published):
            try:
                target = repo_path / relative
                original = originals[relative]
                if original is None:
                    if target.exists():
                        target.unlink()
                else:
                    rollback_temp = target.with_name(
                        target.name + ".arle-rollback-" + uuid.uuid4().hex + ".tmp"
                    )
                    rollback_temp.write_bytes(original)
                    os.replace(rollback_temp, target)
            except Exception as rollback_exc:  # noqa: BLE001 - report failed recovery
                rollback_errors.append(f"{relative}: {rollback_exc}")
        for directory in reversed(created_dirs):
            with contextlib.suppress(OSError):
                directory.rmdir()
        if rollback_errors:
            raise ArleError(
                "apply_failed",
                "Registration apply failed and rollback was incomplete: "
                + "; ".join(rollback_errors),
            ) from exc
        if isinstance(exc, ArleError):
            raise
        raise ArleError(
            "apply_failed",
            "Registration apply failed; all published files were rolled back: "
            f"{type(exc).__name__}: {exc}",
        ) from exc


def run_registration(
    repo: str | Path,
    candidate_path: str | Path,
    family: str,
    *,
    apply: bool = False,
    expected_revision: str | None = None,
) -> dict[str, object]:
    """Command-facing orchestration: load candidates, propose, validate, apply."""
    if apply and not expected_revision:
        raise ArleError(
            "usage_error", "--apply requires --expected-revision from a dry-run proposal"
        )
    if not apply and expected_revision:
        raise ArleError(
            "usage_error", "--expected-revision is only valid together with --apply"
        )
    candidates = load_candidates(candidate_path)
    proposal = build_proposal(repo, candidates, family)
    if apply and expected_revision != proposal.revision:
        raise ArleError(
            "revision_mismatch",
            f"expected revision {expected_revision!r} does not match the current "
            f"repository revision {proposal.revision!r}; re-run --dry-run",
        )
    validate_proposal(repo, proposal)
    if not apply:
        return proposal.to_data(applied=False)
    apply_proposal(repo, proposal, expected_revision or "")
    return proposal.to_data(applied=True)

