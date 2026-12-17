"""Stable citation export for ARLE works (T17).

Registered works keep the citekey and original BibTeX entry imported by T07.
External works get a deterministic hash-derived citekey.  Rendering is a
read-only SELECT over the local catalog: nothing here writes the database or
references/library.bib.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from .catalog import canonical_alias
from .errors import ArleError
from .repo_import import BibTeXParseError, parse_bibtex

STYLES = ("bibtex", "csl-json")

_CSL_TYPES = {
    "article": "article-journal",
    "inproceedings": "paper-conference",
    "conference": "paper-conference",
    "incollection": "chapter",
    "inbook": "chapter",
    "book": "book",
    "phdthesis": "thesis",
    "mastersthesis": "thesis",
    "techreport": "report",
    "misc": "document",
    "unpublished": "manuscript",
    "online": "webpage",
    "electronic": "webpage",
    "webpage": "webpage",
    "software": "software",
    "dataset": "dataset",
}

_ACCENTS = {
    '"': "\u0308",
    "'": "\u0301",
    "^": "\u0302",
    "~": "\u0303",
    "=": "\u0304",
    ".": "\u0307",
    "u": "\u0306",
    "v": "\u030c",
    "H": "\u030b",
    "c": "\u0327",
    "d": "\u0323",
    "b": "\u0331",
    "t": "\u0361",
}
_ACCENT_PATTERN = re.compile(r"\\([\"'^~=.uvHtcdb])\s*\{?([A-Za-z])\}?")
_ESCAPED = {r"\&": "&", r"\%": "%", r"\$": "$", r"\#": "#", r"\_": "_"}
_YEAR_PATTERN = re.compile(r"(?<!\d)(\d{4})(?!\d)")
_DOI_VALUE_PATTERN = re.compile(r"10\.\d{4,9}/\S+")
_ARXIV_VALUE_PATTERN = re.compile(
    r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?",
    re.IGNORECASE,
)


def _is_bibtex_atom(value: str) -> bool:
    """True when a value cannot change BibTeX field structure inside braces."""
    if not value:
        return False
    return not any(
        character.isspace() or ord(character) < 32 or character in "\\{}"
        for character in value
    )


def _valid_arxiv_value(value: str) -> bool:
    return _is_bibtex_atom(value) and _ARXIV_VALUE_PATTERN.fullmatch(value) is not None


def _valid_doi_value(value: str) -> bool:
    return _is_bibtex_atom(value) and _DOI_VALUE_PATTERN.fullmatch(value) is not None


def _valid_url_value(value: str) -> bool:
    if not _is_bibtex_atom(value):
        return False
    try:
        parts = urlsplit(value)
        parts.hostname
        parts.port
    except ValueError:
        return False
    return parts.scheme.lower() in {"http", "https"} and bool(parts.netloc)


def _latex_to_text(value: str) -> str:
    """Light presentation cleanup for CSL values only (raw BibTeX stays intact)."""

    def accent(match: re.Match[str]) -> str:
        mark = _ACCENTS[match.group(1)]
        return unicodedata.normalize("NFC", match.group(2) + mark)

    text = _ACCENT_PATTERN.sub(accent, value)
    for escaped, replacement in _ESCAPED.items():
        text = text.replace(escaped, replacement)
    text = text.replace("{", "").replace("}", "")
    return " ".join(text.split())


def _split_top_level(value: str, separator: str) -> list[str]:
    """Split on a separator outside braces (BibTeX name lists and commas)."""
    parts: list[str] = []
    depth = 0
    start = 0
    index = 0
    needle = separator.lower()
    lowered = value.lower()
    while index < len(value):
        character = value[index]
        if character == "\\":
            index += 2
            continue
        if character == "{":
            depth += 1
        elif character == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and lowered.startswith(needle, index):
            parts.append(value[start:index])
            index += len(needle)
            start = index
            continue
        index += 1
    parts.append(value[start:])
    return [part.strip() for part in parts if part.strip()]


def _is_single_brace_group(value: str) -> bool:
    if not (value.startswith("{") and value.endswith("}")):
        return False
    depth = 0
    for index, character in enumerate(value):
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0 and index != len(value) - 1:
                return False
    return depth == 0


def _csl_name(raw: str) -> dict[str, str] | None:
    raw = raw.strip()
    if not raw or raw.casefold() == "others":
        return None
    if _is_single_brace_group(raw):
        literal = _latex_to_text(raw[1:-1])
        return {"literal": literal} if literal else None
    pieces = _split_top_level(raw, ",")
    if len(pieces) == 1:
        plain = _latex_to_text(raw)
        words = plain.split()
        if not words:
            return None
        if len(words) == 1:
            return {"family": words[0]}
        return {"family": words[-1], "given": " ".join(words[:-1])}
    family = _latex_to_text(pieces[0])
    if not family:
        return None
    if len(pieces) == 2:
        given = _latex_to_text(pieces[1])
        name = {"family": family}
        if given:
            name["given"] = given
        return name
    name = {"family": family}
    suffix = _latex_to_text(pieces[1])
    given = _latex_to_text(pieces[-1])
    if given:
        name["given"] = given
    if suffix:
        name["suffix"] = suffix
    return name


def _csl_names(raw: str | None) -> list[dict[str, str]]:
    if not raw or not raw.strip():
        return []
    names: list[dict[str, str]] = []
    for part in _split_top_level(raw, " and "):
        name = _csl_name(part)
        if name is not None:
            names.append(name)
    return names


def _first_field(fields: dict[str, str], *names: str) -> str | None:
    for name in names:
        value = fields.get(name)
        if value is not None and value.strip():
            return value.strip()
    return None


def _issued(year_text: str | None) -> dict[str, list[list[int]]] | None:
    if not year_text:
        return None
    match = _YEAR_PATTERN.search(year_text)
    if match is None:
        return None
    year = int(match.group(1))
    if not 1000 <= year <= 2999:
        return None
    return {"date-parts": [[year]]}


def _entry_for_bibtex(bibtex: str, citekey: str) -> tuple[str, dict[str, str]]:
    try:
        entries = parse_bibtex(bibtex)
    except BibTeXParseError as exc:
        raise ArleError(
            "invalid_citation", f"Stored BibTeX for citekey {citekey!r} is malformed: {exc}"
        ) from exc
    for entry in entries:
        if entry.key == citekey:
            return entry.entry_type, entry.fields
    raise ArleError(
        "invalid_citation",
        f"Stored BibTeX does not contain the imported citekey {citekey!r}",
    )


def _csl_from_fields(
    entry_type: str, fields: dict[str, str], citekey: str
) -> dict[str, object]:
    item: dict[str, object] = {
        "id": citekey,
        "type": _CSL_TYPES.get(entry_type, "document"),
    }
    title = _first_field(fields, "title")
    if title is not None:
        item["title"] = _latex_to_text(title)
    authors = _csl_names(_first_field(fields, "author"))
    if authors:
        item["author"] = authors
    editors = _csl_names(_first_field(fields, "editor"))
    if editors:
        item["editor"] = editors
    issued = _issued(_first_field(fields, "year"))
    if issued is not None:
        item["issued"] = issued
    container = _first_field(fields, "journal", "journaltitle", "booktitle")
    if container is not None:
        item["container-title"] = _latex_to_text(container)
    for source, target in (("volume", "volume"), ("number", "issue")):
        value = _first_field(fields, source)
        if value is not None:
            item[target] = _latex_to_text(value)
    pages = _first_field(fields, "pages")
    if pages is not None:
        item["page"] = re.sub(r"-{2,}", "-", _latex_to_text(pages))
    publisher = _first_field(fields, "publisher")
    if publisher is not None:
        item["publisher"] = _latex_to_text(publisher)
    doi = _first_field(fields, "doi")
    if doi is not None:
        item["DOI"] = _latex_to_text(doi)
    url = _first_field(fields, "url")
    if url is not None:
        item["URL"] = _latex_to_text(url)
    note = _first_field(fields, "note")
    if note is not None:
        item["note"] = _latex_to_text(note)
    return item


def external_citekey(work_id: str) -> str:
    """Deterministic citekey for a Work without an imported citation association."""
    digest = hashlib.sha256(work_id.encode("utf-8")).hexdigest()[:16]
    return "ext-" + digest


def _external_fields(
    title: str, year: int | None, aliases: tuple[str, ...]
) -> tuple[dict[str, str], tuple[str, ...]]:
    """Citation metadata derived only from stored Work fields and aliases.

    Alias-derived values are emitted only after their syntax is validated: a
    stored alias must never be able to close a BibTeX field or add a new one.
    """
    fields: dict[str, str] = {"title": title}
    if year is not None:
        fields["year"] = str(year)
    invalid: set[str] = set()

    arxiv_candidates = sorted(
        {alias[6:].strip() for alias in aliases if alias.startswith("arxiv:")} - {""}
    )
    arxiv_ids = [value for value in arxiv_candidates if _valid_arxiv_value(value)]
    if arxiv_ids:
        fields["eprint"] = arxiv_ids[0]
        fields["archiveprefix"] = "arXiv"
    elif arxiv_candidates:
        invalid.add("eprint")

    doi_candidates = sorted(
        {alias[4:].strip() for alias in aliases if alias.startswith("doi:")} - {""}
    )
    dois = [value for value in doi_candidates if _valid_doi_value(value)]
    if dois:
        fields["doi"] = dois[0]
    elif doi_candidates:
        invalid.add("doi")

    url_candidates = sorted(
        {alias for alias in aliases if alias.startswith(("http://", "https://"))}
    )
    urls = [value for value in url_candidates if _valid_url_value(value)]
    if urls:
        fields["url"] = urls[0]
    elif url_candidates:
        invalid.add("url")

    if "url" not in fields:
        if arxiv_ids:
            fields["url"] = "https://arxiv.org/abs/" + arxiv_ids[0]
        elif dois:
            fields["url"] = "https://doi.org/" + dois[0]
    return fields, tuple(sorted(invalid))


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


def _escape_bibtex_title(value: str) -> str:
    """Escape every character that could alter the brace-delimited value."""
    text = " ".join(value.split())
    return "".join(_BIBTEX_TEXT_ESCAPES.get(character, character) for character in text)


def _render_external_bibtex(citekey: str, fields: dict[str, str]) -> str:
    field_names = (
        ("title", "title"),
        ("year", "year"),
        ("eprint", "eprint"),
        ("archiveprefix", "archivePrefix"),
        ("doi", "doi"),
        ("url", "url"),
    )
    parts: list[str] = []
    for key, bib_name in field_names:
        value = fields.get(key)
        if value is None or not value.strip():
            continue
        if key == "title":
            value = _escape_bibtex_title(value)
        else:
            value = " ".join(value.split())
            if not _is_bibtex_atom(value):
                continue
        parts.append(f"  {bib_name} = {{{value}}}")
    return "@misc{" + citekey + ",\n" + ",\n".join(parts) + "\n}"


@dataclass(frozen=True)
class CitationExport:
    """Rendered citation data plus diagnostics for the JSON envelope."""

    data: dict[str, object]
    warnings: list[dict[str, str]]


@dataclass(frozen=True)
class _CitationContext:
    work_id: str
    aliases: tuple[str, ...]
    citekey: str
    origin: str
    entry_type: str
    fields: dict[str, str]
    invalid_fields: tuple[str, ...]
    bibtex: str | None


def _resolve_reference(connection: sqlite3.Connection, reference: str) -> str | None:
    value = reference.strip()
    if not value:
        return None
    row = connection.execute(
        "SELECT work_id FROM works WHERE work_id = ?", (value,)
    ).fetchone()
    if row is not None:
        return str(row[0])
    row = connection.execute(
        "SELECT work_id FROM work_aliases WHERE alias = ?", (canonical_alias(value),)
    ).fetchone()
    return None if row is None else str(row[0])


def _load_context(connection: sqlite3.Connection, work_id: str) -> _CitationContext:
    work = connection.execute(
        "SELECT work_id, title, year FROM works WHERE work_id = ?", (work_id,)
    ).fetchone()
    if work is None:
        raise ArleError("work_not_found", f"Work not found: {work_id!r}")
    aliases = tuple(
        str(row[0])
        for row in connection.execute(
            "SELECT alias FROM work_aliases WHERE work_id = ? "
            "ORDER BY is_canonical DESC, alias ASC",
            (work_id,),
        )
    )
    citation = connection.execute(
        "SELECT citekey, bibtex FROM work_citations WHERE work_id = ?", (work_id,)
    ).fetchone()
    if citation is not None:
        entry_type, fields = _entry_for_bibtex(citation["bibtex"], citation["citekey"])
        return _CitationContext(
            work_id=work_id,
            aliases=aliases,
            citekey=str(citation["citekey"]),
            origin="registered",
            entry_type=entry_type,
            fields=fields,
            invalid_fields=(),
            bibtex=str(citation["bibtex"]),
        )
    fields, invalid_fields = _external_fields(str(work["title"]), work["year"], aliases)
    return _CitationContext(
        work_id=work_id,
        aliases=aliases,
        citekey=external_citekey(work_id),
        origin="external",
        entry_type="misc",
        fields=fields,
        invalid_fields=invalid_fields,
        bibtex=None,
    )


def _metadata_warnings(
    work_id: str,
    fields: dict[str, str],
    invalid_fields: tuple[str, ...] = (),
) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    for field in ("title", "author", "year"):
        if not (fields.get(field) or "").strip():
            warnings.append(
                {
                    "code": "citation_metadata_missing",
                    "message": (
                        f"Work {work_id}: missing {field} metadata; omitted from the "
                        "citation instead of being fabricated."
                    ),
                }
            )
    for field in invalid_fields:
        warnings.append(
            {
                "code": "citation_metadata_invalid",
                "message": (
                    f"Work {work_id}: invalid {field} metadata from an alias; omitted "
                    "from the citation instead of being emitted unsafely."
                ),
            }
        )
    return warnings


_MARKDOWN_TEXT_ESCAPES = {
    "\\": "\\\\",
    "*": "\\*",
    "_": "\\_",
    "[": "\\[",
    "]": "\\]",
    "<": "&lt;",
    ">": "&gt;",
    "&": "&amp;",
    "|": "\\|",
}


def _markdown_escape_text(value: str) -> str:
    """Make metadata safe as Markdown link text (collapse breaks, escape HTML)."""
    text = " ".join(value.split())
    return "".join(_MARKDOWN_TEXT_ESCAPES.get(character, character) for character in text)


def _markdown_source_link(url: str, version: str | None) -> str:
    label = url if not version else f"{url} ({version})"
    escaped_label = _markdown_escape_text(label)
    destination = quote(url, safe=":/?#[]@!$&'*+,;=-._~%")
    return f"[{escaped_label}]({destination})"


def _source_link(
    url: str, version: str | None, version_id: str | None, kind: str | None
) -> dict[str, object]:
    return {
        "url": url,
        "version": version,
        "version_id": version_id,
        "kind": kind,
        "markdown": _markdown_source_link(url, version),
    }


def _source_links(
    connection: sqlite3.Connection, context: _CitationContext
) -> list[dict[str, object]]:
    links: list[dict[str, object]] = []
    rows = connection.execute(
        "SELECT version_id, kind, source_url, version_label FROM document_versions "
        "WHERE work_id = ? AND source_url IS NOT NULL "
        "ORDER BY COALESCE(version_label, ''), version_id",
        (context.work_id,),
    ).fetchall()
    for row in rows:
        url = str(row["source_url"]).strip()
        if not url:
            continue
        links.append(
            _source_link(url, row["version_label"], str(row["version_id"]), str(row["kind"]))
        )
    if not links:
        url = (context.fields.get("url") or "").strip()
        if url:
            links.append(_source_link(url, None, None, None))
    return links


def render_citations(
    connection: sqlite3.Connection,
    references: list[str] | tuple[str, ...],
    style: str,
) -> CitationExport:
    """Render one deterministic citation per distinct requested Work."""
    if style not in STYLES:
        raise ArleError(
            "invalid_style", f"style must be one of: {', '.join(STYLES)}"
        )
    work_ids: list[str] = []
    unknown: list[str] = []
    for reference in references:
        work_id = _resolve_reference(connection, reference)
        if work_id is None:
            unknown.append(reference)
        elif work_id not in work_ids:
            work_ids.append(work_id)
    if unknown:
        raise ArleError(
            "work_not_found",
            "Work not found: " + ", ".join(sorted({repr(item) for item in unknown})),
        )
    contexts = [_load_context(connection, work_id) for work_id in work_ids]
    contexts.sort(key=lambda context: (context.citekey, context.work_id))
    warnings: list[dict[str, str]] = []
    for context in contexts:
        warnings.extend(
            _metadata_warnings(context.work_id, context.fields, context.invalid_fields)
        )
    if style == "bibtex":
        citations: list[dict[str, object]] = []
        for context in contexts:
            text = (
                context.bibtex
                if context.bibtex is not None
                else _render_external_bibtex(context.citekey, context.fields)
            )
            citations.append(
                {
                    "work_id": context.work_id,
                    "citekey": context.citekey,
                    "origin": context.origin,
                    "source_links": _source_links(connection, context),
                    "bibtex": text,
                }
            )
        data: dict[str, object] = {
            "style": style,
            "total": len(citations),
            "citations": citations,
            "bibtex": "\n\n".join(str(item["bibtex"]) for item in citations),
        }
        return CitationExport(data=data, warnings=warnings)
    csl_citations: list[dict[str, object]] = []
    for context in contexts:
        item = _csl_from_fields(context.entry_type, context.fields, context.citekey)
        csl_citations.append(
            {
                "work_id": context.work_id,
                "citekey": context.citekey,
                "origin": context.origin,
                "source_links": _source_links(connection, context),
                "csl": item,
            }
        )
    data = {
        "style": style,
        "total": len(csl_citations),
        "citations": csl_citations,
        "csl": [item["csl"] for item in csl_citations],
    }
    return CitationExport(data=data, warnings=warnings)
