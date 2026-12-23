"""Persistent positional inverted index. The only module that runs SQL."""

from .codec import decode_positions, encode_positions
from .connection import AlreadyExistsError, NotFoundError, StorageError
from .reader import SqliteIndexReader
from .repository import Collection, DocumentRecord, FileRecord, Repository, UnitRecord
from .store import IndexStore
from .writer import SqliteIndexWriter, make_fingerprint

__all__ = [
    "AlreadyExistsError",
    "Collection",
    "DocumentRecord",
    "FileRecord",
    "IndexStore",
    "NotFoundError",
    "Repository",
    "SqliteIndexReader",
    "SqliteIndexWriter",
    "StorageError",
    "UnitRecord",
    "decode_positions",
    "encode_positions",
    "make_fingerprint",
]
