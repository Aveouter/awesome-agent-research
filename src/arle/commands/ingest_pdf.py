"""ingest-pdf: optional local PDF ingest with page-addressable passages."""
from __future__ import annotations

from ..db import use_database
from ..document_store import ParsedInput, ingest_parsed
from ..envelope import CommandResult, success
from ..errors import ArleError
from ..parsers.pdf import PAGE_OCR_REQUIRED, load_pdf, page_warnings

NAME = "ingest-pdf"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Ingest an explicit local PDF into page-addressable passages (needs the pdf extra).",
    )
    parser.add_argument(
        "--work-id", required=True, metavar="ID", help="Existing local Work id."
    )
    parser.add_argument(
        "--input",
        required=True,
        metavar="PATH",
        help="Explicit local .pdf file (never downloaded).",
    )
    parser.add_argument(
        "--source-url",
        default=None,
        metavar="URL",
        help="Optional provenance URL recorded as metadata; never fetched.",
    )
    parser.add_argument(
        "--version-label",
        default=None,
        metavar="LABEL",
        help="Optional human-readable version label.",
    )
    parser.set_defaults(handler=handle_ingest_pdf)


def _require_extractable_text(parsed_pdf) -> None:
    """Reject a PDF with no text before opening the database and naming the reason."""
    if parsed_pdf.blocks:
        return
    ocr_pages = [
        str(page.page)
        for page in parsed_pdf.pages
        if page.status == PAGE_OCR_REQUIRED
    ]
    if ocr_pages:
        raise ArleError(
            "ocr_required",
            "PDF contains no extractable text; OCR is required for page(s) "
            + ", ".join(ocr_pages)
            + ".",
        )
    raise ArleError(
        "pdf_inaccessible",
        "No page of the PDF could be read; no text was extracted or stored.",
    )


def handle_ingest_pdf(args) -> CommandResult:
    # Validate and parse the explicit local file before touching the database.
    parsed_pdf = load_pdf(args.input)
    _require_extractable_text(parsed_pdf)
    with use_database(args.db) as connection:
        outcome = ingest_parsed(
            connection,
            args.work_id,
            ParsedInput(
                kind="pdf",
                sha256=parsed_pdf.sha256,
                blocks=parsed_pdf.blocks,
            ),
            source_url=args.source_url,
            version_label=args.version_label,
        )
    data = outcome.to_dict()
    data["page_count"] = parsed_pdf.page_count
    data["pages"] = [page.to_dict() for page in parsed_pdf.pages]
    return success(data, warnings=page_warnings(parsed_pdf))
