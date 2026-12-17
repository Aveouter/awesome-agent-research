"""Public dataclasses for the ARLE local catalog."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Work:
    """A canonical work in the local ARLE catalog.

    The JSON form is exactly the five fields below, in this order.
    """

    work_id: str
    title: str
    year: int | None
    aliases: list[str]
    repo_paper_id: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "work_id": self.work_id,
            "title": self.title,
            "year": self.year,
            "aliases": list(self.aliases),
            "repo_paper_id": self.repo_paper_id,
        }
