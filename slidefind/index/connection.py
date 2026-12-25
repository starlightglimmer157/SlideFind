"""SQLite connections, schema setup, transactions and parameter batching.

Every connection gets ``PRAGMA foreign_keys=ON`` (SQLite keeps it per
connection) and WAL journaling. The schema is applied from ``schema.sql``
exactly as written, once, when the database is new.
"""

import os
import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from importlib.resources import files
from itertools import count
from typing import TypeVar

T = TypeVar("T")

SCHEMA_TABLES = frozenset(
    {"collections", "documents", "files", "units", "unit_fields", "terms", "postings"}
)
BUSY_TIMEOUT_MS = 5_000
# Upper bound on parameters per statement. SQLite's own limit (32,766 by
# default since 3.32, 999 before) is respected when it is lower.
MAX_BATCH = 500
_RESERVED_PARAMETERS = 8  # room for the non-list parameters of a query

_PRAGMA_LINE = re.compile(r"(?im)^\s*PRAGMA[^;]*;\s*$")
_savepoint_ids = count(1)


class StorageError(Exception):
    """Base class for index storage errors."""


class NotFoundError(StorageError, LookupError):
    """A collection, document, file or unit does not exist."""


class AlreadyExistsError(StorageError):
    """A unique value (such as a collection root) is already stored."""


def schema_sql() -> str:
    return files("slidefind.index").joinpath("schema.sql").read_text(encoding="utf-8")


def connect(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Open an index database, creating the schema if the file is new.

    ``path`` may be ``":memory:"`` for tests; WAL does not apply there.
    Raises StorageError if the file cannot be opened or holds another schema.
    """
    try:
        connection = sqlite3.connect(path, isolation_level=None)
    except sqlite3.Error as exc:
        raise StorageError(f"cannot open index database {path}: {exc}") from exc
    try:
        _configure(connection, str(path))
        _ensure_schema(connection, str(path))
    except sqlite3.Error as exc:  # e.g. "file is not a database"
        connection.close()
        raise StorageError(f"cannot open index database {path}: {exc}") from exc
    except BaseException:
        connection.close()
        raise
    return connection


def _configure(connection: sqlite3.Connection, path: str) -> None:
    connection.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    connection.execute("PRAGMA foreign_keys=ON")
    if connection.execute("PRAGMA foreign_keys").fetchone() != (1,):
        raise StorageError("this SQLite build does not enforce foreign keys")
    mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    if mode != "wal" and path != ":memory:":
        raise StorageError(f"could not enable WAL journaling for {path} (got {mode!r})")


def _ensure_schema(connection: sqlite3.Connection, path: str) -> None:
    tables = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if SCHEMA_TABLES <= tables:
        return
    if tables:  # partly created, or some other application's database
        raise StorageError(
            f"{path} is not a SlideFind index: expected tables "
            f"{sorted(SCHEMA_TABLES)}, found {sorted(tables)}"
        )
    # PRAGMAs cannot change journaling inside a transaction and are already
    # applied by _configure, so only the DDL runs here, atomically.
    ddl = _PRAGMA_LINE.sub("", schema_sql())
    connection.executescript(f"BEGIN IMMEDIATE;\n{ddl}\nCOMMIT;")


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Write transaction. Commits on success, rolls back on any exception.

    Nested use becomes a savepoint, so an inner failure rolls back only the
    inner work and re-raises.
    """
    if connection.in_transaction:
        name = f"sp_{next(_savepoint_ids)}"
        connection.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            connection.execute(f"ROLLBACK TO {name}")
            connection.execute(f"RELEASE {name}")
            raise
        connection.execute(f"RELEASE {name}")
        return
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


@contextmanager
def read_snapshot(connection: sqlite3.Connection) -> Iterator[None]:
    """Read transaction: every query inside sees the same committed state."""
    if connection.in_transaction:
        yield
        return
    connection.execute("BEGIN DEFERRED")
    try:
        yield
    finally:
        connection.execute("COMMIT")


def batch_size(connection: sqlite3.Connection) -> int:
    limit = connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
    return max(1, min(MAX_BATCH, limit - _RESERVED_PARAMETERS))


def batches(connection: sqlite3.Connection, items: Sequence[T]) -> Iterator[Sequence[T]]:
    """Split ``items`` into chunks that fit in one statement's parameters."""
    size = batch_size(connection)
    for start in range(0, len(items), size):
        yield items[start : start + size]


def placeholders(n: int) -> str:
    return ",".join("?" * n)
