"""Optional PyMuPDF-backed, page-addressable PDF block extraction (ARLE T11).

PDF bytes are untrusted data: nothing is executed, downloaded or fetched, and no
content is inferred.  PyMuPDF is imported lazily so the standard-library-only
base install keeps working; install the optional extra with
``python -m pip install -e ".[pdf]"`` to enable this parser.
"""
from __future__ import annotations

import hashlib
import importlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from ..errors import ArleError
from . import ParsedBlock, normalize_text

# The PDF path shares the T10 local-input byte cap and adds a page cap.
MAX_PDF_INPUT_BYTES = 25 * 1024 * 1024  # 25 MiB, same limit as T10
MAX_PDF_PAGES = 1000

PAGE_EXTRACTED = "extracted"
PAGE_OCR_REQUIRED = "ocr_required"
PAGE_INACCESSIBLE = "inaccessible"


@dataclass(frozen=True)
class PdfPage:
    """One 1-based page outcome reported by a PDF parse."""

    page: int
    status: str
    block_count: int

    def to_dict(self) -> dict[str, object]:
        return {
            "page": self.page,
            "status": self.status,
            "block_count": self.block_count,
        }


@dataclass(frozen=True)
class ParsedPdf:
    """A validated local PDF parsed into normalized blocks and page states."""

    sha256: str
    blocks: tuple[ParsedBlock, ...]
    pages: tuple[PdfPage, ...]

    @property
    def page_count(self) -> int:
        return len(self.pages)


def _load_pymupdf():
    """Import the optional dependency only when PDF parsing is actually used."""
    try:
        return importlib.import_module("pymupdf")
    except ImportError as exc:
        raise ArleError(
            "pdf_dependency_missing",
            "PDF parsing requires the optional PyMuPDF dependency; install it with: "
            "python -m pip install -e \".[pdf]\"",
        ) from exc


def _blocks_from_raw(raw_blocks, page_number: int) -> list[ParsedBlock]:
    """Keep text blocks only, in PyMuPDF reading order, with 1-based block ids."""
    blocks: list[ParsedBlock] = []
    for raw in raw_blocks:
        if len(raw) < 7 or raw[6] != 0:
            continue
        text = normalize_text(raw[4])
        if not text:
            continue
        bbox = [float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3])]
        blocks.append(
            ParsedBlock(
                section=None,
                text=text,
                locator={
                    "format": "pdf",
                    "page": page_number,
                    "block": len(blocks) + 1,
                    "bbox": bbox,
                },
            )
        )
    return blocks


def parse_pdf(data: bytes, *, max_pages: int = MAX_PDF_PAGES) -> ParsedPdf:
    """Parse explicit PDF bytes into paragraph blocks with page/block/bbox locators.

    Pages are numbered from 1; blocks are numbered from 1 per page in reading
    order.  A page with no text blocks is ``ocr_required``; a page whose text
    cannot be read is ``inaccessible``.  Both states are reported and never
    guessed.  All pages produce a ``PdfPage`` entry even when no block exists.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("parse_pdf expects PDF bytes")
    data = bytes(data)
    if not data:
        raise ArleError("invalid_pdf", "PDF input is empty")
    if max_pages < 1:
        raise ValueError("max_pages must be at least 1")

    pymupdf = _load_pymupdf()
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ArleError("invalid_pdf", f"Cannot open PDF: {exc}") from exc

    try:
        # Needs a password: no password prompt, no guessing, no OCR attempt.
        if getattr(document, "needs_pass", False) or getattr(
            document, "is_encrypted", False
        ):
            raise ArleError(
                "pdf_encrypted",
                "The PDF is encrypted and inaccessible without a password; "
                "no content was extracted.",
            )
        try:
            page_count = document.page_count
        except Exception as exc:
            raise ArleError("invalid_pdf", f"Cannot read the PDF page count: {exc}") from exc
        if page_count < 1:
            raise ArleError("invalid_pdf", "The PDF contains no pages")
        if page_count > max_pages:
            raise ArleError(
                "pdf_page_limit_exceeded",
                f"PDF has {page_count} pages, exceeding the {max_pages}-page limit; "
                "no content was extracted.",
            )

        blocks: list[ParsedBlock] = []
        pages: list[PdfPage] = []
        for index in range(page_count):
            page_number = index + 1
            try:
                page = document.load_page(index)
                raw_blocks = page.get_text("blocks", sort=True)
                page_blocks = _blocks_from_raw(raw_blocks, page_number)
            except Exception:
                pages.append(PdfPage(page_number, PAGE_INACCESSIBLE, 0))
                continue
            blocks.extend(page_blocks)
            if page_blocks:
                pages.append(PdfPage(page_number, PAGE_EXTRACTED, len(page_blocks)))
            else:
                pages.append(PdfPage(page_number, PAGE_OCR_REQUIRED, 0))
        return ParsedPdf(
            sha256=hashlib.sha256(data).hexdigest(),
            blocks=tuple(blocks),
            pages=tuple(pages),
        )
    finally:
        document.close()


def page_warnings(parsed: ParsedPdf) -> list[dict[str, str]]:
    """Return one explicit warning per page whose text is missing or unreadable."""
    warnings: list[dict[str, str]] = []
    for page in parsed.pages:
        if page.status == PAGE_OCR_REQUIRED:
            warnings.append(
                {
                    "code": "ocr_required",
                    "message": f"Page {page.page} has no extractable text; OCR is required.",
                }
            )
        elif page.status == PAGE_INACCESSIBLE:
            warnings.append(
                {
                    "code": "pdf_page_inaccessible",
                    "message": f"Page {page.page} could not be read; no text was extracted.",
                }
            )
    return warnings


def load_pdf(path: str | os.PathLike[str]) -> ParsedPdf:
    """Validate an explicit local .pdf file, read it once, and parse its bytes."""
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
            "input_not_regular_file", f"Input must be a regular file: {input_path}"
        )
    if info.st_size > MAX_PDF_INPUT_BYTES:
        raise ArleError(
            "input_too_large",
            f"Input exceeds the 25 MiB limit ({info.st_size} bytes): {input_path}",
        )
    if input_path.suffix.lower() != ".pdf":
        raise ArleError(
            "unsupported_input_type",
            f"Unsupported input type {input_path.suffix or '(none)'}; expected .pdf",
        )
    try:
        with open(input_path, "rb") as handle:
            opened = os.fstat(handle.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise ArleError(
                    "input_not_regular_file", f"Input must be a regular file: {input_path}"
                )
            data = handle.read(MAX_PDF_INPUT_BYTES + 1)
    except ArleError:
        raise
    except OSError as exc:
        raise ArleError(
            "input_unreadable", f"Cannot read input file {input_path}: {exc}"
        ) from exc
    if len(data) > MAX_PDF_INPUT_BYTES:
        raise ArleError(
            "input_too_large",
            f"Input exceeds the 25 MiB limit ({len(data)} bytes): {input_path}",
        )
    return parse_pdf(data)
