"""Local document versions and traceable passages (ARLE T10).

All state lives in the caller-provided SQLite connection and all documents come
from explicit local files.  Nothing here performs network I/O or writes files.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .errors import ArleError
from .parsers import ParsedBlock
from .parsers.html_text import parse_document

MAX_INPUT_BYTES = 25 * 1024 * 1024  # 25 MiB

DOCUMENT_VERSION_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/document-version",
)
PASSAGE_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL,
    "https://github.com/Aveouter/awesome-agent-research/arle/passage",
)

_INPUT_KINDS = {".html": "html", ".htm": "html", ".txt": "text"}
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class DocumentVersion:
    """One ingested source document snapshots a Work (five public fields)."""

    version_id: str
    work_id: str
    sha256: str
    source_url: str | None
    version_label: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "version_id": self.version_id,
            "work_id": self.work_id,
            "sha256": self.sha256,
            "source_url": self.source_url,
            "version_label": self.version_label,
        }


@dataclass(frozen=True)
class Passage:
    """One addressable paragraph with its section label and source locator."""

    passage_id: str
    version_id: str
    section: str | None
    ordinal: int
    text: str
    locator: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "passage_id": self.passage_id,
            "version_id": self.version_id,
            "section": self.section,
            "ordinal": self.ordinal,
            "text": self.text,
            "locator": self.locator,
        }


@dataclass(frozen=True)
class PassageSummary:
    """Passage metadata without its text; the default CLI listing shape."""

    passage_id: str
    version_id: str
    section: str | None
    ordinal: int
    locator: dict[str, object]
    content_sha256: str

    def to_dict(self) -> dict[str, object]:
        return {
            "passage_id": self.passage_id,
            "version_id": self.version_id,
            "section": self.section,
            "ordinal": self.ordinal,
            "locator": self.locator,
            "content_sha256": self.content_sha256,
        }


@dataclass(frozen=True)
class IngestOutcome:
    """The result of one ingest attempt (created is False for a duplicate)."""

    version: DocumentVersion
    passages: tuple[PassageSummary, ...]
    created: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version.to_dict(),
            "passage_count": len(self.passages),
            "created": self.created,
            "passages": [passage.to_dict() for passage in self.passages],
        }


@dataclass(frozen=True)
class ParsedInput:
    """A validated local input file already split into normalized blocks."""

    kind: str
    sha256: str
    blocks: tuple[ParsedBlock, ...]


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def version_id_for(work_id: str, kind: str, sha256: str) -> str:
    """Deterministic identity of a Work's document version."""
    return str(uuid.uuid5(DOCUMENT_VERSION_NAMESPACE, f"{work_id}\n{kind}\n{sha256}"))


def passage_id_for(version_id: str, ordinal: int, text_sha256: str) -> str:
    """Deterministic identity bound to version, ordinal and content hash."""
    return str(
        uuid.uuid5(PASSAGE_NAMESPACE, f"{version_id}\n{ordinal}\n{text_sha256}")
    )


def _optional_metadata(value: object, field_name: str, error_code: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ArleError(error_code, f"{field_name} must be a non-empty string or null")
    value = value.strip()
    if not value:
        raise ArleError(error_code, f"{field_name} must not be blank")
    return value


def _serialize_locator(locator: object) -> str:
    if not isinstance(locator, dict) or not locator:
        raise ValueError("locator must be a non-empty JSON object")
    try:
        return json.dumps(
            locator, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"locator must be JSON-serializable: {exc}") from exc


def _build_passages(
    version_id: str, blocks: Sequence[ParsedBlock]
) -> list[tuple[Passage, str, str]]:
    """Return (Passage, content_sha256, serialized locator) triples."""
    built: list[tuple[Passage, str, str]] = []
    for ordinal, block in enumerate(blocks, start=1):
        if not isinstance(block, ParsedBlock):
            raise ValueError("blocks must contain arle.parsers.ParsedBlock instances")
        if not isinstance(block.text, str) or not block.text.strip():
            raise ValueError("every passage block must have non-empty text")
        if block.section is not None and not isinstance(block.section, str):
            raise ValueError("a passage block's section must be a string or None")
        locator_text = _serialize_locator(block.locator)
        digest = content_sha256(block.text)
        passage = Passage(
            passage_id=passage_id_for(version_id, ordinal, digest),
            version_id=version_id,
            section=block.section,
            ordinal=ordinal,
            text=block.text,
            locator=block.locator,
        )
        built.append((passage, digest, locator_text))
    return built


def _summary(passage: Passage, digest: str) -> PassageSummary:
    return PassageSummary(
        passage_id=passage.passage_id,
        version_id=passage.version_id,
        section=passage.section,
        ordinal=passage.ordinal,
        locator=passage.locator,
        content_sha256=digest,
    )


def ingest_blocks(
    connection: sqlite3.Connection,
    work_id: str,
    *,
    kind: str,
    sha256: str,
    blocks: Sequence[ParsedBlock],
    source_url: str | None = None,
    version_label: str | None = None,
) -> IngestOutcome:
    """Insert one document version and its passages in a single transaction.

    Re-submitting exactly the same (work_id, kind, sha256) returns the stored
    outcome with created=False.  The same version id with different metadata,
    or a fresh parse that disagrees with the stored passages, raises
    ingest_conflict and leaves the database unchanged.
    """
    if not isinstance(work_id, str) or not work_id.strip():
        raise ArleError("work_not_found", "work_id must be a non-empty Work id")
    work_id = work_id.strip()
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError("kind must be a non-empty string")
    kind = kind.strip()
    if not isinstance(sha256, str) or not _SHA256_HEX.fullmatch(sha256):
        raise ValueError("sha256 must be a lowercase 64-character hex digest")
    source_url = _optional_metadata(source_url, "source_url", "invalid_source_url")
    version_label = _optional_metadata(
        version_label, "version_label", "invalid_version_label"
    )
    if not blocks:
        raise ArleError("empty_document", "The document produced no passages")

    work = connection.execute(
        "SELECT 1 FROM works WHERE work_id = ?", (work_id,)
    ).fetchone()
    if work is None:
        raise ArleError("work_not_found", f"No Work with work_id {work_id!r}")

    version_id = version_id_for(work_id, kind, sha256)
    version = DocumentVersion(version_id, work_id, sha256, source_url, version_label)
    built = _build_passages(version_id, blocks)
    summaries = tuple(_summary(passage, digest) for passage, digest, _ in built)

    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise ArleError(
            "database_error", f"Could not start an ingest transaction: {exc}"
        ) from exc
    try:
        row = connection.execute(
            "SELECT work_id, kind, sha256, source_url, version_label "
            "FROM document_versions WHERE version_id = ?",
            (version_id,),
        ).fetchone()
        if row is None:
            connection.execute(
                "INSERT INTO document_versions "
                "(version_id, work_id, kind, sha256, source_url, version_label) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (version_id, work_id, kind, sha256, source_url, version_label),
            )
            connection.executemany(
                "INSERT INTO passages "
                "(passage_id, version_id, section, ordinal, text, locator, content_sha256) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        passage.passage_id,
                        passage.version_id,
                        passage.section,
                        passage.ordinal,
                        passage.text,
                        locator_text,
                        digest,
                    )
                    for passage, digest, locator_text in built
                ],
            )
            created = True
        else:
            wanted = (work_id, kind, sha256, source_url, version_label)
            if tuple(row) != wanted:
                raise ArleError(
                    "ingest_conflict",
                    f"version {version_id} already exists with different metadata "
                    "(work_id, kind, sha256, source_url, version_label); "
                    "refusing to overwrite its provenance",
                )
            stored = [
                tuple(item)
                for item in connection.execute(
                    "SELECT passage_id, section, ordinal, text, locator, content_sha256 "
                    "FROM passages WHERE version_id = ? ORDER BY ordinal",
                    (version_id,),
                )
            ]
            expected = [
                (
                    passage.passage_id,
                    passage.section,
                    passage.ordinal,
                    passage.text,
                    locator_text,
                    digest,
                )
                for passage, digest, locator_text in built
            ]
            if stored != expected:
                raise ArleError(
                    "ingest_conflict",
                    f"stored passages for version {version_id} differ from a fresh "
                    "parse; the parser output changed for the same content",
                )
            created = False
        connection.commit()
    except ArleError:
        connection.rollback()
        raise
    except sqlite3.Error as exc:
        connection.rollback()
        raise ArleError(
            "database_error", f"Ingesting the document failed: {exc}"
        ) from exc
    except Exception:
        connection.rollback()
        raise
    return IngestOutcome(version=version, passages=summaries, created=created)


def load_input(path: str | os.PathLike[str]) -> ParsedInput:
    """Validate an explicit local HTML/text file and parse it into blocks."""
    raw_path = os.fspath(path)
    if not raw_path:
        raise ArleError("input_not_found", "Input path must not be empty")
    input_path = Path(raw_path)
    try:
        info = os.stat(input_path, follow_symlinks=False)
    except FileNotFoundError as exc:
        raise ArleError("input_not_found", f"Input file not found: {input_path}") from exc
    except OSError as exc:
        raise ArleError(
            "input_unreadable", f"Cannot inspect input file {input_path}: {exc}"
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise ArleError(
            "input_symlink", f"Input must not be a symbolic link: {input_path}"
        )
    if stat.S_ISDIR(info.st_mode):
        raise ArleError(
            "input_directory", f"Input must be a file, not a directory: {input_path}"
        )
    if not stat.S_ISREG(info.st_mode):
        raise ArleError(
            "input_not_regular_file",
            f"Input must be a regular file: {input_path}",
        )
    if info.st_size > MAX_INPUT_BYTES:
        raise ArleError(
            "input_too_large",
            f"Input exceeds the 25 MiB limit ({info.st_size} bytes): {input_path}",
        )
    suffix = input_path.suffix.lower()
    kind = _INPUT_KINDS.get(suffix)
    if kind is None:
        raise ArleError(
            "unsupported_input_type",
            f"Unsupported input type {suffix or '(none)'}; "
            "expected .html, .htm or .txt",
        )
    try:
        with open(input_path, "rb") as handle:
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise ArleError(
                    "input_not_regular_file",
                    f"Input must be a regular file: {input_path}",
                )
            data = handle.read(MAX_INPUT_BYTES + 1)
    except ArleError:
        raise
    except OSError as exc:
        raise ArleError(
            "input_unreadable", f"Cannot read input file {input_path}: {exc}"
        ) from exc
    if len(data) > MAX_INPUT_BYTES:
        raise ArleError(
            "input_too_large",
            f"Input exceeds the 25 MiB limit ({len(data)} bytes): {input_path}",
        )
    digest = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ArleError(
            "invalid_encoding", f"Input is not valid UTF-8 text: {exc}"
        ) from exc
    if "\x00" in text:
        raise ArleError(
            "invalid_encoding", "Input contains NUL bytes and is not readable UTF-8 text"
        )
    if not text.strip():
        raise ArleError("empty_document", f"Input has no text: {input_path}")
    blocks = parse_document(text, kind)
    if not blocks:
        raise ArleError(
            "empty_document", f"Input produced no passages: {input_path}"
        )
    return ParsedInput(kind=kind, sha256=digest, blocks=tuple(blocks))


def ingest_parsed(
    connection: sqlite3.Connection,
    work_id: str,
    parsed: ParsedInput,
    *,
    source_url: str | None = None,
    version_label: str | None = None,
) -> IngestOutcome:
    return ingest_blocks(
        connection,
        work_id,
        kind=parsed.kind,
        sha256=parsed.sha256,
        blocks=parsed.blocks,
        source_url=source_url,
        version_label=version_label,
    )


def ingest_file(
    connection: sqlite3.Connection,
    work_id: str,
    path: str | os.PathLike[str],
    *,
    source_url: str | None = None,
    version_label: str | None = None,
) -> IngestOutcome:
    """Read, validate, parse and store an explicit local HTML/text document."""
    return ingest_parsed(
        connection,
        work_id,
        load_input(path),
        source_url=source_url,
        version_label=version_label,
    )


def get_passage(
    connection: sqlite3.Connection, passage_id: str
) -> tuple[Passage, DocumentVersion, str]:
    """Read one authorized passage and its document version by passage id."""
    row = connection.execute(
        "SELECT p.passage_id, p.version_id, p.section, p.ordinal, p.text, p.locator, "
        "p.content_sha256, v.work_id, v.sha256, v.source_url, v.version_label "
        "FROM passages p JOIN document_versions v ON v.version_id = p.version_id "
        "WHERE p.passage_id = ?",
        (passage_id,),
    ).fetchone()
    if row is None:
        raise ArleError(
            "passage_not_found", f"No passage with passage_id {passage_id!r}"
        )
    passage = Passage(
        passage_id=row[0],
        version_id=row[1],
        section=row[2],
        ordinal=row[3],
        text=row[4],
        locator=json.loads(row[5]),
    )
    version = DocumentVersion(
        version_id=row[1],
        work_id=row[7],
        sha256=row[8],
        source_url=row[9],
        version_label=row[10],
    )
    return passage, version, row[6]


def list_passages(
    connection: sqlite3.Connection, version_id: str
) -> tuple[DocumentVersion, list[PassageSummary]]:
    """List passage metadata in ordinal order for a stored document version."""
    row = connection.execute(
        "SELECT work_id, sha256, source_url, version_label "
        "FROM document_versions WHERE version_id = ?",
        (version_id,),
    ).fetchone()
    if row is None:
        raise ArleError(
            "version_not_found", f"No document version with version_id {version_id!r}"
        )
    version = DocumentVersion(
        version_id=version_id,
        work_id=row[0],
        sha256=row[1],
        source_url=row[2],
        version_label=row[3],
    )
    summaries = [
        PassageSummary(
            passage_id=item[0],
            version_id=item[1],
            section=item[2],
            ordinal=item[3],
            locator=json.loads(item[4]),
            content_sha256=item[5],
        )
        for item in connection.execute(
            "SELECT passage_id, version_id, section, ordinal, locator, content_sha256 "
            "FROM passages WHERE version_id = ? ORDER BY ordinal",
            (version_id,),
        )
    ]
    return version, summaries
