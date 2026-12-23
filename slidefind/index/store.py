"""IndexStore: one SQLite connection with its reader, writer and repository."""

import os
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from types import TracebackType

from .connection import connect, read_snapshot
from .reader import SqliteIndexReader
from .repository import Repository
from .writer import SqliteIndexWriter


class IndexStore:
    """Owns one connection. Use one store per thread.

    SQLite connections refuse use from a thread other than the one that
    opened them, so a background indexing worker opens its own store.
    """

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection
        self.reader = SqliteIndexReader(connection)
        self.repository = Repository(connection)

    @classmethod
    def open(cls, path: str | os.PathLike[str]) -> "IndexStore":
        """Open or create the index at ``path`` (``":memory:"`` for tests)."""
        return cls(connect(path))

    def writer(self, parser_versions: Mapping[str, str]) -> SqliteIndexWriter:
        """A writer on this store's connection. See SqliteIndexWriter."""
        return SqliteIndexWriter(self._connection, parser_versions)

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Reads inside see one consistent committed state of the index.

        Use it around all reads that serve one search, so a concurrent writer
        committing midway cannot mix statistics from two index versions.
        """
        with read_snapshot(self._connection):
            yield

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "IndexStore":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
