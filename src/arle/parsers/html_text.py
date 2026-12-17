"""Standard-library HTML and plain-text block extraction for ARLE.

The document is untrusted data: nothing is executed, fetched or resolved on the
network.  Only the Python standard library is used.
"""
from __future__ import annotations

from html.parser import HTMLParser

from . import ParsedBlock, normalize_text

_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
# A document head is metadata, not readable content; scripts, styles and
# template fragments are never shown as text either.
_HIDDEN_TAGS = frozenset({"head", "script", "style", "template", "title"})
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "caption",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "header",
        "hgroup",
        "hr",
        "html",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)


class _HtmlBlockParser(HTMLParser):
    """Collect H1-H6 section labels and text blocks with source positions."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[ParsedBlock] = []
        self._parts: list[str] = []
        self._locator: tuple[int, int] | None = None
        self._section: str | None = None
        self._heading_parts: list[str] | None = None
        self._hidden_tags: list[str] = []

    def _flush(self) -> None:
        text = normalize_text("".join(self._parts))
        if text:
            line, column = self._locator or (1, 0)
            self.blocks.append(
                ParsedBlock(
                    section=self._section,
                    text=text,
                    locator={"format": "html", "line": line, "column": column},
                )
            )
        self._parts = []
        self._locator = None

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        # HTML allows an omitted </head>; <body> implicitly closes the head.
        if tag == "body" and "head" in self._hidden_tags:
            self._hidden_tags.clear()
        if tag in _HIDDEN_TAGS:
            self._hidden_tags.append(tag)
            return
        if self._hidden_tags:
            return
        if tag in _HEADING_TAGS:
            self._flush()
            self._heading_parts = []
            return
        if self._heading_parts is not None:
            if tag == "br":
                self._heading_parts.append(" ")
            return
        if tag == "br":
            if self._parts:
                self._parts.append("\n")
            return
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _HIDDEN_TAGS:
            if tag in self._hidden_tags:
                while self._hidden_tags and self._hidden_tags.pop() != tag:
                    pass
            return
        if self._hidden_tags:
            return
        if tag in _HEADING_TAGS:
            if self._heading_parts is not None:
                heading = normalize_text("".join(self._heading_parts))
                if heading:
                    self._section = heading
                self._heading_parts = None
            return
        if self._heading_parts is not None:
            return
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._hidden_tags or not data:
            return
        if self._heading_parts is not None:
            self._heading_parts.append(data)
            return
        if self._locator is None and data.strip():
            line, column = self.getpos()
            prefix = data[: len(data) - len(data.lstrip())]
            pieces = prefix.split("\n")
            if len(pieces) > 1:
                line += len(pieces) - 1
                column = len(pieces[-1])
            else:
                column += len(pieces[0])
            self._locator = (line, column)
        self._parts.append(data)

    def finish(self) -> None:
        self.close()
        self._flush()


def parse_html(text: str) -> list[ParsedBlock]:
    """Split HTML into paragraph blocks labelled by their latest H1-H6 heading."""
    parser = _HtmlBlockParser()
    parser.feed(text)
    parser.finish()
    return parser.blocks


def parse_text(text: str) -> list[ParsedBlock]:
    """Split plain text into paragraphs separated by blank lines."""
    blocks: list[ParsedBlock] = []
    buffer: list[str] = []
    start_line = 0
    start_column = 0

    def flush() -> None:
        nonlocal buffer
        if buffer:
            blocks.append(
                ParsedBlock(
                    section=None,
                    text=normalize_text(" ".join(buffer)),
                    locator={
                        "format": "text",
                        "line": start_line,
                        "column": start_column,
                    },
                )
            )
            buffer = []

    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            if not buffer:
                start_line = number
                start_column = len(line) - len(line.lstrip())
            buffer.append(line)
        else:
            flush()
    flush()
    return blocks


def parse_document(text: str, kind: str) -> list[ParsedBlock]:
    """Dispatch on the explicitly supplied document kind (never on content)."""
    if kind == "html":
        return parse_html(text)
    if kind == "text":
        return parse_text(text)
    raise ValueError(f"Unsupported document kind: {kind!r}")
