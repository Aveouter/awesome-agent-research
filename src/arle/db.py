"""Explicit local SQLite database selection and connection setup."""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from .errors import ArleError
from .migrations import apply_migrations

DATABASE_ENV_VAR = "ARLE_DB"


def _git_ancestor(path: Path) -> Path | None:
    parent = path.parent
    for candidate in (parent, *parent.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def resolve_database_path(
    db_option: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Resolve --db or ARLE_DB and refuse databases inside a Git work tree."""
    values = os.environ if environ is None else environ
    raw = (db_option or "").strip() or values.get(DATABASE_ENV_VAR, "").strip()
    if not raw:
        raise ArleError(
            "database_not_configured",
            f"Provide --db PATH or set {DATABASE_ENV_VAR} to a SQLite database path.",
        )
    path = Path(raw).expanduser()
    try:
        path = path.resolve()
    except OSError as exc:
        raise ArleError("database_error", f"Cannot resolve database path: {exc}") from exc
    repo = _git_ancestor(path)
    if repo is not None:
        raise ArleError(
            "database_in_git_repo",
            f"Refusing to use a database inside a Git work tree ({repo}); "
            "keep ARLE databases outside the repository.",
        )
    if path.exists() and path.is_dir():
        raise ArleError("database_error", f"Database path is a directory: {path}")
    return path


def open_database(
    db_option: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> sqlite3.Connection:
    """Open the database and bring its ordered migrations up to date."""
    path = resolve_database_path(db_option, environ)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(path))
    except (OSError, sqlite3.Error) as exc:
        raise ArleError("database_error", f"Cannot open database {path}: {exc}") from exc
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        apply_migrations(connection)
    except Exception:
        connection.close()
        raise
    return connection


@contextmanager
def use_database(
    db_option: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Iterator[sqlite3.Connection]:
    connection = open_database(db_option, environ)
    try:
        yield connection
    finally:
        connection.close()
