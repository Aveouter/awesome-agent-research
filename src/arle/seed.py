"""Synthetic fixture validation and idempotent, atomic Work seeding."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .catalog import canonical_alias, work_id_for_alias
from .errors import ArleError

FIXTURE_SCHEMA_VERSION = "1.0"
_TOP_LEVEL_FIELDS = frozenset({"schema_version", "works"})
_WORK_FIELDS = frozenset({"title", "year", "aliases", "repo_paper_id"})


@dataclass(frozen=True)
class SeedWork:
    work_id: str
    title: str
    year: int | None
    aliases: tuple[str, ...]
    repo_paper_id: str | None


@dataclass(frozen=True)
class SeedReport:
    works_inserted: int
    works_existing: int
    aliases_inserted: int
    aliases_existing: int
    total_works: int

    def to_dict(self) -> dict[str, int]:
        return {
            "works_inserted": self.works_inserted,
            "works_existing": self.works_existing,
            "aliases_inserted": self.aliases_inserted,
            "aliases_existing": self.aliases_existing,
            "total_works": self.total_works,
        }


def _invalid(message: str) -> ArleError:
    return ArleError("invalid_fixture", message)


def load_fixture(path: str | Path) -> object:
    fixture_path = Path(path)
    try:
        text = fixture_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ArleError(
            "fixture_unreadable", f"Cannot read fixture file {fixture_path}: {exc}"
        ) from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise _invalid(
            f"Fixture is not valid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}"
        ) from exc


def validate_fixture(payload: object) -> list[SeedWork]:
    if not isinstance(payload, dict):
        raise _invalid("Fixture must be a JSON object")
    unknown = sorted(set(payload) - _TOP_LEVEL_FIELDS)
    if unknown:
        raise _invalid("Unknown fixture field(s): " + ", ".join(unknown))
    if payload.get("schema_version", FIXTURE_SCHEMA_VERSION) != FIXTURE_SCHEMA_VERSION:
        raise _invalid(
            f"Unsupported fixture schema_version: {payload.get('schema_version')!r}"
        )
    works = payload.get("works")
    if not isinstance(works, list):
        raise _invalid("Fixture must contain a works list")
    seeds: list[SeedWork] = []
    for index, item in enumerate(works):
        context = f"works[{index}]"
        if not isinstance(item, dict):
            raise _invalid(f"{context} must be an object")
        unknown = sorted(set(item) - _WORK_FIELDS)
        if unknown:
            raise _invalid(f"{context} has unknown field(s): " + ", ".join(unknown))
        if "title" not in item:
            raise _invalid(f"{context}.title is required")
        title = item["title"]
        if not isinstance(title, str) or not title.strip():
            raise _invalid(f"{context}.title must be a non-empty string")
        title = title.strip()
        if "aliases" not in item:
            raise _invalid(f"{context}.aliases is required")
        raw_aliases = item["aliases"]
        if not isinstance(raw_aliases, list) or not raw_aliases:
            raise _invalid(f"{context}.aliases must be a non-empty list")
        aliases: list[str] = []
        seen: set[str] = set()
        for alias_index, raw_alias in enumerate(raw_aliases):
            if not isinstance(raw_alias, str):
                raise _invalid(f"{context}.aliases[{alias_index}] must be a string")
            alias = canonical_alias(raw_alias)
            if not alias:
                raise _invalid(f"{context}.aliases[{alias_index}] must not be blank")
            if alias in seen:
                raise _invalid(f"{context}.aliases contains duplicate alias {alias!r}")
            seen.add(alias)
            aliases.append(alias)
        year = item.get("year")
        if year is not None:
            if isinstance(year, bool) or not isinstance(year, int):
                raise _invalid(f"{context}.year must be an integer or null")
            if not 1000 <= year <= 2999:
                raise _invalid(f"{context}.year must be between 1000 and 2999")
        repo_paper_id = item.get("repo_paper_id")
        if repo_paper_id is not None:
            if not isinstance(repo_paper_id, str) or not repo_paper_id.strip():
                raise _invalid(f"{context}.repo_paper_id must be a non-empty string or null")
            repo_paper_id = repo_paper_id.strip()
        seeds.append(
            SeedWork(
                work_id=work_id_for_alias(aliases[0]),
                title=title,
                year=year,
                aliases=tuple(aliases),
                repo_paper_id=repo_paper_id,
            )
        )
    return seeds


def seed_fixture(connection: sqlite3.Connection, payload: object) -> SeedReport:
    """Insert or verify every fixture Work in one immediate transaction."""
    seeds = validate_fixture(payload)
    works_inserted = works_existing = 0
    aliases_inserted = aliases_existing = 0
    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise ArleError("database_error", f"Could not start a seed transaction: {exc}") from exc
    try:
        for seed in seeds:
            row = connection.execute(
                "SELECT title, year, repo_paper_id FROM works WHERE work_id = ?",
                (seed.work_id,),
            ).fetchone()
            if row is not None:
                existing = (row[0], row[1], row[2])
                if existing != (seed.title, seed.year, seed.repo_paper_id):
                    raise ArleError(
                        "seed_conflict",
                        f"work {seed.work_id} already exists with different metadata; "
                        "refusing to overwrite it",
                    )
                works_existing += 1
            else:
                if seed.repo_paper_id is not None:
                    owner = connection.execute(
                        "SELECT work_id FROM works WHERE repo_paper_id = ?",
                        (seed.repo_paper_id,),
                    ).fetchone()
                    if owner is not None:
                        raise ArleError(
                            "seed_conflict",
                            f"repo_paper_id {seed.repo_paper_id!r} already belongs to work {owner[0]}",
                        )
                connection.execute(
                    "INSERT INTO works (work_id, title, year, repo_paper_id) VALUES (?, ?, ?, ?)",
                    (seed.work_id, seed.title, seed.year, seed.repo_paper_id),
                )
                works_inserted += 1
            for alias_index, alias in enumerate(seed.aliases):
                existing_alias = connection.execute(
                    "SELECT work_id, is_canonical FROM work_aliases WHERE alias = ?",
                    (alias,),
                ).fetchone()
                if existing_alias is None:
                    connection.execute(
                        "INSERT INTO work_aliases (alias, work_id, is_canonical) VALUES (?, ?, ?)",
                        (alias, seed.work_id, 1 if alias_index == 0 else 0),
                    )
                    aliases_inserted += 1
                elif existing_alias[0] != seed.work_id:
                    raise ArleError(
                        "seed_conflict",
                        f"alias {alias!r} already belongs to work {existing_alias[0]}, "
                        f"not {seed.work_id}",
                    )
                else:
                    if alias_index == 0 and not existing_alias[1]:
                        raise ArleError(
                            "seed_conflict",
                            f"alias {alias!r} is not the canonical alias of work {seed.work_id}",
                        )
                    aliases_existing += 1
        total_works = connection.execute("SELECT COUNT(*) FROM works").fetchone()[0]
        connection.commit()
    except ArleError:
        connection.rollback()
        raise
    except sqlite3.Error as exc:
        connection.rollback()
        raise ArleError("database_error", f"Seeding failed: {exc}") from exc
    except Exception:
        connection.rollback()
        raise
    return SeedReport(
        works_inserted=works_inserted,
        works_existing=works_existing,
        aliases_inserted=aliases_inserted,
        aliases_existing=aliases_existing,
        total_works=int(total_works),
    )
