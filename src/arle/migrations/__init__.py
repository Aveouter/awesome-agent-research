"""Ordered SQL migrations exported by numbered stdlib Python modules.

Each sibling NNNN_slug.py module exports VERSION, NAME and SQL strings; the
runner records its checksum in the schema_migrations ledger.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ..errors import ArleError

MIGRATIONS_DIR = Path(__file__).resolve().parent
_MIGRATION_FILE = re.compile(r"^(?P<version>\d{4})_(?P<slug>[a-z0-9][a-z0-9_]*)\.py$")
_LEDGER = "schema_migrations"


class MigrationError(ArleError):
    def __init__(self, message: str) -> None:
        super().__init__("migration_error", message)


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    path: Path
    checksum: str
    sql: str


def _load_migration_module(path: Path, version: str, slug: str):
    module_name = f"_arle_migration_{version}_{slug}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise MigrationError(f"Cannot load migration module {path.name}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise MigrationError(f"Cannot execute migration module {path.name}: {exc}") from exc
    return module


def discover_migrations(directory: str | Path | None = None) -> list[Migration]:
    """Load NNNN_slug.py migration modules in numeric order; prefixes must be unique."""
    base = Path(directory) if directory is not None else MIGRATIONS_DIR
    if not base.is_dir():
        raise MigrationError(f"Migration directory not found: {base}")
    migrations: list[Migration] = []
    seen: dict[str, str] = {}
    for path in sorted(base.iterdir(), key=lambda item: item.name):
        if path.is_dir() or path.suffix.lower() != ".py" or path.name.startswith("_"):
            continue
        match = _MIGRATION_FILE.match(path.name)
        if match is None:
            raise MigrationError(
                f"Invalid migration filename {path.name!r}; expected NNNN_lower_snake.py"
            )
        version = match.group("version")
        if version in seen:
            raise MigrationError(
                f"Duplicate migration prefix {version}: {seen[version]} and {path.name}"
            )
        seen[version] = path.name
        module = _load_migration_module(path, version, match.group("slug"))
        module_version = getattr(module, "VERSION", None)
        module_name = getattr(module, "NAME", None)
        sql = getattr(module, "SQL", None)
        if module_version != version:
            raise MigrationError(
                f"Migration {path.name} VERSION must equal its filename prefix {version!r}"
            )
        if module_name != path.stem:
            raise MigrationError(
                f"Migration {path.name} NAME must equal its module stem {path.stem!r}"
            )
        if not isinstance(sql, str) or not sql.strip():
            raise MigrationError(f"Migration {path.name} must export a non-empty SQL string")
        migrations.append(
            Migration(
                version=version,
                name=module_name,
                path=path,
                checksum=hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                sql=sql,
            )
        )
    migrations.sort(key=lambda migration: int(migration.version))
    return migrations


def _split_statements(sql: str, name: str) -> list[str]:
    statements: list[str] = []
    buffer: list[str] = []
    for character in sql:
        buffer.append(character)
        if character == ";" and sqlite3.complete_statement("".join(buffer)):
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer.clear()
    if "".join(buffer).strip():
        raise MigrationError(f"Migration {name} ends with an incomplete SQL statement")
    return statements


def _read_ledger(connection: sqlite3.Connection) -> dict[str, str]:
    return {
        row[0]: row[1]
        for row in connection.execute(
            "SELECT version, checksum FROM schema_migrations ORDER BY version"
        )
    }


def _check_ledger(applied: dict[str, str], migrations: list[Migration]) -> None:
    """Reject unknown versions, checksum drift, and gaps in the applied prefix."""
    known = {migration.version for migration in migrations}
    unknown = sorted(set(applied) - known)
    if unknown:
        raise MigrationError(
            "Database has applied migrations not present on disk: " + ", ".join(unknown)
        )
    missing: str | None = None
    for migration in migrations:
        if migration.version in applied:
            if missing is not None:
                raise MigrationError(
                    f"Migration ledger has a gap: {migration.version} is applied "
                    f"but {missing} is missing"
                )
            if applied[migration.version] != migration.checksum:
                raise MigrationError(
                    f"Migration {migration.name} checksum changed after it was applied"
                )
        elif missing is None:
            missing = migration.version


def apply_migrations(
    connection: sqlite3.Connection,
    directory: str | Path | None = None,
) -> list[str]:
    """Apply pending migrations in order and return the versions applied now.

    Each migration and its ledger row commit in one explicit transaction.
    """
    migrations = discover_migrations(directory)
    if connection.in_transaction:
        connection.commit()
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY,"
            " name TEXT NOT NULL,"
            " checksum TEXT NOT NULL,"
            " applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ")"
        )
        connection.commit()
    except sqlite3.Error as exc:
        raise MigrationError(f"Cannot create the migration ledger: {exc}") from exc
    applied = _read_ledger(connection)
    _check_ledger(applied, migrations)
    newly_applied: list[str] = []
    for migration in migrations:
        if migration.version in applied:
            continue
        statements = _split_statements(migration.sql, migration.name)
        try:
            connection.execute("BEGIN IMMEDIATE")
            # Another opener may have applied migrations while we waited for
            # the write lock.  Re-read and re-validate the ledger under it.
            current = _read_ledger(connection)
            _check_ledger(current, migrations)
            if migration.version in current:
                connection.commit()
                applied = current
                continue
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations (version, name, checksum) VALUES (?, ?, ?)",
                (migration.version, migration.name, migration.checksum),
            )
            connection.commit()
        except Exception as exc:
            if connection.in_transaction:
                connection.rollback()
            if isinstance(exc, MigrationError):
                raise
            if isinstance(exc, sqlite3.Error):
                raise MigrationError(
                    f"Migration {migration.name} failed: {exc}"
                ) from exc
            raise
        applied = dict(current)
        applied[migration.version] = migration.checksum
        newly_applied.append(migration.version)
    return newly_applied