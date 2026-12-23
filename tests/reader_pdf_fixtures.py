"""Synthetic PDF fixtures for the Reader M0 integration benchmark.

F1 is the six-page reading fixture specified by roadmap #73.  F2 is the
100-page performance sample from #84 (10 groups x 10 pages).  Everything is
generated from a fixed seed into an explicitly supplied temporary directory;
no binary PDF is committed to the repository.

Usage:
    python tests/reader_pdf_fixtures.py --out <directory outside Git>

F1 pages: 1 contents + outline, 2 two-column text (repeated sentence and a
hyphenated line break), 3 formula + Table 1, 4 rotated 90 degrees, 5 image
only, 6 appendix.  Variants add a cross-page paragraph, remove bookmarks,
insert a cover page before F1 (V2), corrupt the bytes, or encrypt the PDF.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

try:
    import pymupdf
except ImportError:  # pragma: no cover - tests skip when the extra is absent
    pymupdf = None


def _require_pymupdf():
    if pymupdf is None:
        raise SystemExit('PyMuPDF is required: python -m pip install -e ".[pdf]"')

SEED = 20261223
PAGE_WIDTH = 612
PAGE_HEIGHT = 792
F1_PAGE_COUNT = 6
F2_GROUPS = 10
F2_PAGES_PER_GROUP = 10
F2_PAGE_COUNT = F2_GROUPS * F2_PAGES_PER_GROUP
F1_TITLE = "Synthetic Evidence Paper for Original Reading Benchmarks"
REPEATED_SENTENCE = "The evidence is stable across both readings."
CROSS_COLUMN_LEFT = "This sentence starts near the bottom of the left column and"
CROSS_COLUMN_RIGHT = "continues at the top of the right column."
F1_PAGE_MARKERS = [f"F1-PAGE-{n:02d}" for n in range(1, F1_PAGE_COUNT + 1)]
V2_COVER_MARKER = "F1-V2-PAGE-01"
ENCRYPTED_USER_PASSWORD = "reader-fixture"
ENCRYPTED_OWNER_PASSWORD = "reader-owner"
TABLE1_CAPTION = "Table 1. Synthetic results for the integration fixture."
HYPHEMATION_LINES = ("A hyphenated word: exam-", "ple crosses the line break.")

LEFT_X = 48
RIGHT_X = 320
COLUMN_WIDTH = 244


def _new_document() -> "pymupdf.Document":
    document = pymupdf.open()
    document.set_metadata({"title": F1_TITLE, "author": "ARLE fixture generator",
                           "subject": "Synthetic Reader M0 fixture; not a real paper",
                           "creator": "tests/reader_pdf_fixtures.py"})
    return document


def _text(page, x, y, text, size=10.0, color=(0.05, 0.05, 0.05), font="helv"):
    page.insert_text((x, y), text, fontname=font, fontsize=size, color=color)


def _header(page, marker, extra=""):
    _text(page, 48, 28, marker, size=8, color=(0.35, 0.35, 0.35))
    if extra:
        width = pymupdf.get_text_length(extra, fontname="helv", fontsize=8)
        _text(page, max(48, 564 - width), 28, extra, size=8, color=(0.35, 0.35, 0.35))


def _rule(page, y, x0=48, x1=564):
    page.draw_line((x0, y), (x1, y), color=(0.72, 0.72, 0.72), width=0.6)


def _underline(page, x, y, width):
    page.draw_line((x, y + 2), (x + width, y + 2), color=(0.5, 0.5, 0.65), width=0.5)


def _wrap(text, width=COLUMN_WIDTH, size=10.0):
    """Greedy wrap using the same Helvetica metrics as the PDF text."""
    words = text.split()
    lines = []
    current = ""
    for word in words:
        candidate = word if not current else current + " " + word
        if pymupdf.get_text_length(candidate, fontname="helv", fontsize=size) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _write_paragraph(page, x, y, text, size=10.0, leading=13.5, width=COLUMN_WIDTH):
    for line in _wrap(text, width=width, size=size):
        _text(page, x, y, line, size=size)
        y += leading
    return y


def _image_page_pixmap(marker: str, title: str, palette: str):
    """Render a deterministic raster page.  Its text is pixels, not a text layer."""
    scratch = pymupdf.open()
    page = scratch.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    page.draw_rect(page.rect, color=None, fill=(0.96, 0.97, 0.99))
    colors = {
        "blue": (0.16, 0.35, 0.62),
        "green": (0.16, 0.48, 0.35),
        "amber": (0.63, 0.42, 0.10),
    }
    ink = colors.get(palette, colors["blue"])
    for i, (top, bottom) in enumerate([(0.02, 0.18), (0.31, 0.37), (0.72, 0.78)]):
        page.draw_rect(pymupdf.Rect(36, PAGE_HEIGHT * top, PAGE_WIDTH - 36, PAGE_HEIGHT * bottom),
                       color=None, fill=tuple(min(1.0, c + 0.7) for c in ink))
    page.insert_text((48, 150), marker, fontname="hebo", fontsize=32, color=ink)
    page.insert_text((48, 190), title, fontname="helv", fontsize=16, color=ink)
    page.insert_text((48, 224), "Raster-only page: no PDF text layer.", fontsize=11,
                     fontname="helv", color=ink)
    for i in range(12):
        page.draw_rect(pymupdf.Rect(48 + i * 42, 450, 78 + i * 42, 480),
                       color=None, fill=tuple(min(1.0, c + 0.55) for c in ink))
    page.draw_line((48, 500), (PAGE_WIDTH - 48, 500), color=ink, width=2)
    page.insert_text((48, 540), "Synthetic image; generated from the shared fixture seed.", fontsize=11,
                     fontname="helv", color=ink)
    pixmap = page.get_pixmap(dpi=72, alpha=False)
    scratch.close()
    return pixmap


def _insert_raster_page(page, marker: str, title: str, palette: str):
    pixmap = _image_page_pixmap(marker, title, palette)
    page.insert_image(page.rect, pixmap=pixmap)


def _build_f1_document() -> "pymupdf.Document":
    document = _new_document()

    # Page 1: contents + document outline.
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _header(page, F1_PAGE_MARKERS[0], "SYNTHETIC - NOT A REAL PAPER")
    _text(page, 48, 110, "Synthetic Evidence Paper", size=30, font="hebo")
    _text(page, 48, 150, "for Original Reading Benchmarks", size=24, font="hebo")
    _text(page, 48, 190, "Generated by tests/reader_pdf_fixtures.py from a fixed seed.", size=11)
    _text(page, 48, 210, "This is synthetic test material, not a real study.", size=11)
    _rule(page, 236)
    _text(page, 48, 280, "Contents", size=18, font="hebo")
    entries = [
        ("1  Contents", 1), ("2  Two-Column Evidence", 2),
        ("3  Formula and Table 1", 3), ("4  Rotated Plate", 4),
        ("5  Image Only", 5), ("6  Appendix A", 6),
    ]
    y = 316
    for title, number in entries:
        _text(page, 64, y, title, size=12)
        _text(page, 540, y, str(number), size=12)
        _underline(page, 64, y + 4, 360)
        y += 28
    _text(page, 48, 720, "Fixture seed: 20261223 - F1 is six pages; V2 inserts a cover page.", size=9)

    # Page 2: two columns, a hyphenated line break, the repeated sentence twice.
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _header(page, F1_PAGE_MARKERS[1], "TWO-COLUMN PLATE")
    _text(page, 48, 70, "2  Two-Column Evidence", size=18, font="hebo")
    _rule(page, 84)
    y = 112
    y = _write_paragraph(page, LEFT_X, y,
                         "Left column. Reading order reaches this side before the right column.")
    y = _write_paragraph(page, LEFT_X, y + 4,
                         "This paragraph contains a deliberately hyphenated word: exam-")
    _text(page, LEFT_X, y, HYPHEMATION_LINES[1], size=10)
    y += 26
    _text(page, LEFT_X, y, REPEATED_SENTENCE, size=10)
    y += 28
    y = _write_paragraph(page, LEFT_X, y,
                         "The sentence above is also printed in the right column. This is the first occurrence.")
    _write_paragraph(page, LEFT_X, y + 8,
                     "A little more column text makes the plate resemble a two-column article page.")
    _text(page, LEFT_X, 712, CROSS_COLUMN_LEFT, size=9)
    _text(page, LEFT_X, 726, "(continued in the right column)", size=8, color=(0.4, 0.4, 0.4))

    y = 112
    _text(page, RIGHT_X, y, CROSS_COLUMN_RIGHT, size=10)
    y += 30
    y = _write_paragraph(page, RIGHT_X, y,
                         "Right column. This is the second occurrence; it sits below the continuation line.")
    y += 14
    _text(page, RIGHT_X, y, REPEATED_SENTENCE, size=10)
    y += 30
    y = _write_paragraph(page, RIGHT_X, y,
                         "Only one sentence is repeated verbatim on this page. Unique context follows.")
    y = _write_paragraph(page, RIGHT_X, y + 8,
                         "The right column continues almost to the bottom of the plate.")
    _text(page, RIGHT_X, 712, "End of two-column text. F1-PAGE-02.", size=8, color=(0.4, 0.4, 0.4))

    # Page 3: formula and a real ruled table with a caption.
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _header(page, F1_PAGE_MARKERS[2], "FORMULA + TABLE 1")
    _text(page, 48, 70, "3  Formula and Table 1", size=18, font="hebo")
    _rule(page, 84)
    formula = "L = - sum_i log p(y_i | x_i)          (1)"
    width = pymupdf.get_text_length(formula, fontname="helv", fontsize=16)
    _text(page, (PAGE_WIDTH - width) / 2, 135, formula, size=16)
    _text(page, 48, 165, "The synthetic loss above is reproduced only as a layout and selection target.", size=10)
    _text(page, 80, 240, TABLE1_CAPTION, size=11, font="hebo")
    tx0, ty0, tx1 = 80, 260, 532
    row_h = 24
    rows = [("Method", "n", "Accuracy"), ("Baseline", "12", "71.4"),
            ("Reader", "12", "84.7"), ("Difference", "12", "+13.3")]
    col_edges = [80, 300, 440, 532]
    for r, row in enumerate(rows):
        top = ty0 + r * row_h
        if r == 0:
            page.draw_rect(pymupdf.Rect(tx0, top, tx1, top + row_h), color=None,
                           fill=(0.88, 0.91, 0.95))
        page.draw_rect(pymupdf.Rect(tx0, top, tx1, top + row_h), color=(0.25, 0.25, 0.25), width=0.6)
        for c in range(1, 4):
            page.draw_line((col_edges[c], top), (col_edges[c], top + row_h),
                           color=(0.25, 0.25, 0.25), width=0.6)
        for c, value in enumerate(row):
            _text(page, col_edges[c] + 6, top + 16, value, size=10,
                  font="hebo" if r == 0 else "helv")
    _text(page, 80, ty0 + 4 * row_h + 22,
          "Reported result: +13.3 accuracy points over the Baseline row.", size=10)
    _text(page, 48, 720, "Table 1 is drawn as text plus vector rules; no bitmap is used here.", size=8,
          color=(0.4, 0.4, 0.4))

    # Page 4: a page whose display rotation is 90 degrees.
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    page.set_rotation(90)
    _text(page, 48, 60, "4  Rotated Plate (90 degrees)", size=18, font="hebo")
    _text(page, 48, 100, F1_PAGE_MARKERS[3], size=11)
    _text(page, 48, 130, "This page has /Rotate 90 and text that still belongs to the PDF text layer.", size=11)
    _text(page, 48, 155, "Selection after rotation must use the PDF.js viewport transform, not raw page coordinates.", size=11)
    page.draw_rect(pymupdf.Rect(60, 190, 520, 300), color=(0.2, 0.35, 0.55), width=1.2)
    _text(page, 80, 250, "ROTATED PLATE BOUNDARY - page 4", size=16, color=(0.2, 0.35, 0.55))

    # Page 5: raster image only (no extractable text).
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _insert_raster_page(page, F1_PAGE_MARKERS[4], "5  Image Only", "blue")

    # Page 6: appendix.
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _header(page, F1_PAGE_MARKERS[5], "APPENDIX A")
    _text(page, 48, 70, "6  Appendix A", size=18, font="hebo")
    _rule(page, 84)
    _write_paragraph(page, 48, 112,
                     "Appendix A contains reproducibility notes and no new evidence. "
                     "It exists to verify last-page navigation and bookmark targeting.", size=11, leading=16, width=PAGE_WIDTH - 96)
    _write_paragraph(page, 48, 180,
                     "Generated from seed 20261223. All names, numbers and passages are synthetic.",
                     size=11, leading=16, width=PAGE_WIDTH - 96)
    _text(page, 48, 260, "This is deliberately ordinary text so the appendix does not look special.", size=11)
    _text(page, 48, 720, "F1 ends here. Appendix bookmark points to this page.", size=8, color=(0.4, 0.4, 0.4))

    document.set_toc([
        [1, "Contents", 1],
        [1, "Two-Column Evidence", 2],
        [1, "Formula and Table 1", 3],
        [1, "Rotated Plate", 4],
        [1, "Image Only", 5],
        [1, "Appendix A", 6],
    ])
    return document


def _write_doc(document, path: Path):
    document.save(str(path), garbage=3, deflate=True)


def build_f1(path: Path) -> dict:
    """Write the six-page F1 fixture and return small facts about it."""
    path = Path(path)
    document = _build_f1_document()
    try:
        document.save(str(path), garbage=3, deflate=True)
    finally:
        document.close()
    data = path.read_bytes()
    return {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "pages": F1_PAGE_COUNT, "repeated_sentence": REPEATED_SENTENCE}


def build_f1_variants(directory: Path, f1_path: Path | None = None) -> dict:
    """Write F1 variants next to one another inside ``directory``."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if f1_path is None:
        f1_path = directory / "f1.pdf"
        build_f1(f1_path)
    with pymupdf.open(str(f1_path)) as base:
        f1_doc = pymupdf.open(stream=base.tobytes(), filetype="pdf")
    facts = {}
    try:
        # 7-page V2: insert a cover page at the front and shift bookmarks.
        v2 = pymupdf.open()
        v2.set_metadata({"title": F1_TITLE, "author": "ARLE fixture generator",
                         "subject": "F1 V2 with an inserted cover page"})
        cover = v2.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        _header(cover, V2_COVER_MARKER, "V2 - INSERTED COVER")
        _text(cover, 48, 120, "V2 cover page inserted before F1", size=24, font="hebo")
        _text(cover, 48, 165, "This front page shifts every F1 body page by one.", size=12)
        _text(cover, 48, 190, "The document title stays identical to F1: a title is not a version key.", size=12)
        _text(cover, 48, 720, "V2 is synthetic; it must not reuse F1 annotations.", size=9)
        v2.insert_pdf(f1_doc)
        v2.set_toc([[level, title, page + 1] for level, title, page in f1_doc.get_toc()])
        v2_path = directory / "f1_v2_inserted.pdf"
        v2.save(str(v2_path), garbage=3, deflate=True)
        v2.close()
        facts["f1_v2_inserted.pdf"] = {"pages": 7, "toc_first_page": v2.get_toc() if False else 2}

        # Cross-page paragraph variant: a continuation from page 2 to page 3.
        cross = pymupdf.open(stream=f1_doc.tobytes(), filetype="pdf")
        p2 = cross.load_page(1)
        p3 = cross.load_page(2)
        _text(p2, 48, 748, "CROSS-PAGE paragraph: this evidence note begins on page 2 and", size=8)
        _text(p3, 48, 44, "CROSS-PAGE paragraph: it continues here at the top of page 3.", size=8)
        cross_path = directory / "f1_cross_page.pdf"
        cross.save(str(cross_path), garbage=3, deflate=True)
        cross.close()
        facts["f1_cross_page.pdf"] = {"note": "paragraph continues from page 2 to page 3"}

        # No-bookmarks variant.
        no_bookmarks = pymupdf.open(stream=f1_doc.tobytes(), filetype="pdf")
        no_bookmarks.set_toc([])
        nb_path = directory / "f1_no_bookmarks.pdf"
        no_bookmarks.save(str(nb_path), garbage=3, deflate=True)
        no_bookmarks.close()
        facts["f1_no_bookmarks.pdf"] = {}

        # Corrupt bytes (not a parseable PDF).
        corrupt_path = directory / "f1_corrupt.pdf"
        corrupt_path.write_bytes(b"%PDF-1.7\n% intentionally corrupted Reader fixture\nnot a complete PDF\n")
        facts["f1_corrupt.pdf"] = {}

        # Encrypted fixture: open without a password must fail.
        encrypted_path = directory / "f1_encrypted.pdf"
        enc = pymupdf.open(stream=f1_doc.tobytes(), filetype="pdf")
        enc.save(str(encrypted_path), encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 owner_pw=ENCRYPTED_OWNER_PASSWORD, user_pw=ENCRYPTED_USER_PASSWORD)
        enc.close()
        facts["f1_encrypted.pdf"] = {"passwords": "fixture-only strings in the generator; never user data"}
    finally:
        f1_doc.close()
    return facts


def _random_sentence(rng: random.Random, words: list[str], low=7, high=15) -> str:
    chunk = [rng.choice(words) for _ in range(rng.randint(low, high))]
    chunk[0] = chunk[0].capitalize()
    return " ".join(chunk) + "."


def _write_two_column_page(page, marker: str, group: int, page_no: int, rng: random.Random, words: list[str]):
    _header(page, marker, f"F2 - GROUP {group:02d} - PAGE {page_no:02d}")
    _text(page, 48, 68, f"Group {group:02d} - Two-column text page {page_no}", size=15, font="hebo")
    _rule(page, 80)
    for x in (LEFT_X, RIGHT_X):
        y = 104
        while y < 736:
            sentence = _random_sentence(rng, words)
            lines = _wrap(sentence, width=COLUMN_WIDTH, size=9.2)
            for line in lines:
                _text(page, x, y, line, size=9.2)
                y += 11.5
            y += 3.5
    _text(page, 48, 766, f"{marker} - distinct locator marker", size=8)


def _draw_table(page, x0: int, y0: int, title: str, rng: random.Random):
    _text(page, x0, y0, title, size=11, font="hebo")
    row_h = 21
    for r in range(5):
        top = y0 + 10 + r * row_h
        page.draw_rect(pymupdf.Rect(x0, top, 532, top + row_h), color=(0.25, 0.25, 0.25), width=0.5)
        if r == 0:
            page.draw_rect(pymupdf.Rect(x0, top, 532, top + row_h), color=None,
                           fill=(0.88, 0.91, 0.95))
        for c in (0.36, 0.72):
            xs = x0 + int((532 - x0) * c)
            page.draw_line((xs, top), (xs, top + row_h), color=(0.25, 0.25, 0.25), width=0.5)
    for r in range(5):
        top = y0 + 10 + r * row_h
        vals = [("Setting", "Value", "Note") if r == 0 else (f"Row {r}", str(rng.randint(1, 99)), f"sample {r}")][0]
        cols = [x0 + 5, x0 + int((532 - x0) * 0.36) + 5, x0 + int((532 - x0) * 0.72) + 5]
        for xpos, val in zip(cols, vals):
            _text(page, xpos, top + 15, val, size=9)


def _build_f2_document() -> "pymupdf.Document":
    rng = random.Random(SEED ^ 0xF2F2)
    words = ("attention evidence baseline context paragraph retrieval validation metric token "
             "model reader anchor citation table figure method result sample distribution "
             "robustness latency claim protocol baseline offset window signal").split()
    document = _new_document()
    document.set_metadata({"title": "Synthetic Reader F2 Performance Fixture",
                           "author": "ARLE fixture generator",
                           "subject": "100 pages - 10 groups - deterministic seeded sample"})
    toc = []
    page_markers = []
    for group in range(1, F2_GROUPS + 1):
        for offset in range(1, F2_PAGES_PER_GROUP + 1):
            page_no = (group - 1) * F2_PAGES_PER_GROUP + offset
            marker = f"F2-G{group:02d}-P{offset:02d}"
            page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            page_markers.append(marker)
            if offset <= 6:
                _write_two_column_page(page, marker, group, offset, rng, words)
                kind = "two-column"
            elif offset in (7, 8):
                _header(page, marker, f"F2 - GROUP {group:02d} - TABLE {offset - 6}")
                _text(page, 48, 70, f"Group {group:02d} - Table page {offset - 6}", size=17, font="hebo")
                _rule(page, 84)
                _draw_table(page, 48, 120, f"Table {offset - 6}. Synthetic values for performance scrolling.", rng)
                _text(page, 48, 760, f"{marker} - table page marker", size=9)
                kind = "table"
            elif offset == 9:
                _header(page, marker, f"F2 - GROUP {group:02d} - FORMULA + FIGURE")
                _text(page, 48, 70, f"Group {group:02d} - Formula and Figure", size=17, font="hebo")
                _rule(page, 84)
                formula = "z = softmax(Q K^T / sqrt(d)) V      (1)"
                _text(page, 100, 140, formula, size=18)
                _text(page, 100, 180, "Synthetic display formula; selection target only.", size=10)
                ox, oy = 78, 230
                for i in range(3):
                    rect = pymupdf.Rect(ox + i * 140, oy, ox + i * 140 + 100, oy + 70)
                    page.draw_rect(rect, color=(0.15, 0.32, 0.5), fill=(0.88, 0.92, 0.98), width=1.2)
                    _text(page, rect.x0 + 10, rect.y0 + 40, f"Block {i + 1}", size=12, font="hebo")
                    if i < 2:
                        page.draw_line((rect.x1, rect.y0 + 35), (rect.x1 + 40, rect.y0 + 35),
                                       color=(0.15, 0.32, 0.5), width=1.2)
                _text(page, 78, 335, "Figure 1. A synthetic block diagram (vector illustration).", size=10)
                _text(page, 48, 760, f"{marker} - formula and figure page marker", size=9)
                kind = "formula-figure"
            else:
                _insert_raster_page(page, marker, f"Group {group:02d} - Image only", "green")
                kind = "image-only"
            toc.append([1, f"F2 {marker} - {kind}", page_no])
        toc.append([1, f"F2 group {group:02d} end", group * F2_PAGES_PER_GROUP])
    document.set_toc(toc)
    return document


def build_f2(path: Path) -> dict:
    path = Path(path)
    document = _build_f2_document()
    try:
        document.save(str(path), garbage=3, deflate=True)
    finally:
        document.close()
    data = path.read_bytes()
    return {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "pages": F2_PAGE_COUNT, "groups": F2_GROUPS, "pages_per_group": F2_PAGES_PER_GROUP}


def build_all(out_dir: Path) -> dict:
    """Generate all fixtures and a manifest; return the manifest mapping."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"seed": SEED, "repeated_sentence": REPEATED_SENTENCE, "files": {}}
    f1 = build_f1(out_dir / "f1.pdf")
    manifest["files"]["f1.pdf"] = f1
    manifest["variants"] = build_f1_variants(out_dir, out_dir / "f1.pdf")
    f2 = build_f2(out_dir / "f2.pdf")
    manifest["files"]["f2.pdf"] = f2
    # Basic properties from a fresh reopen (no working-copy state).
    for name in ("f1.pdf", "f1_v2_inserted.pdf", "f1_cross_page.pdf", "f1_no_bookmarks.pdf"):
        return_path = out_dir / name
        with pymupdf.open(str(return_path)) as doc:
            manifest["files"].setdefault(name, {})["pages"] = doc.page_count
            manifest["files"][name]["toc_entries"] = len(doc.get_toc())
    with pymupdf.open(str(out_dir / "f1_encrypted.pdf")) as doc:
        manifest["files"].setdefault("f1_encrypted.pdf", {})["needs_password"] = bool(doc.needs_pass)
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main(argv=None):
    _require_pymupdf()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="temporary directory outside the Git worktree")
    args = parser.parse_args(argv)
    out = Path(args.out)
    try:
        out.resolve().relative_to(Path(__file__).resolve().parents[1])
    except ValueError:
        pass
    else:
        raise SystemExit("--out must be outside the repository worktree")
    manifest = build_all(out)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
