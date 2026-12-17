"""Document parsing helpers shared by ARLE ingestion commands."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ParsedBlock:
    """One normalized text block before it receives a passage identity."""

    section: str | None
    text: str
    locator: dict[str, object]


def normalize_text(value: str) -> str:
    """Collapse all whitespace runs (including newlines) to single spaces."""
    return " ".join(value.split())
