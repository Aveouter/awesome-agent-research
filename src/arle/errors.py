"""Errors reported through the ARLE JSON response envelope."""
from __future__ import annotations


class ArleError(Exception):
    """An expected failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
