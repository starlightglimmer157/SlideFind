"""Collections, files, documents and unit text.

Indexing (B5) and search (B6) use only the methods of Repository, together
with SqliteIndexReader and SqliteIndexWriter. No other module runs SQL.
"""

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from slidefind.models import FieldName

from .connection import (
    AlreadyExistsError,
    NotFoundError,
    batches,
    placeholders,
    transaction,
)
from .reader import ALL_FIELDS
from .writer import delete_documents


@dataclass(frozen=True)
class Collection:
    id: int
    root: str


@dataclass(frozen=True)
class FileRecord:
    id: int
    collection_id: int
    path: str
    size: int | None
    mtime_ns: int | None
    status: str
    error: str | None
    document_id: int | None
    fingerprint: str | None  # of the linked document, None when unlinked


@dataclass(frozen=True)
class DocumentRecord:
    id: int
    collection_id: int
    content_hash: str
    fingerprint: str
    file_type: str
    title: str
    metadata: Mapping[str, str]


@dataclass(frozen=True)
class UnitRecord:
    id: int
    document_id: int
    number: int
    kind: str


_FILE_COLUMNS = (
    "f.id, f.collection_id, f.path, f.size, f.mtime_ns, f.status, f.error, f.document_id, "
    "d.fingerprint FROM files f LEFT JOIN documents d ON d.id = f.document_id"
)
_DOCUMENT_COLUMNS = (
    "id, collection_id, content_hash, fingerprint, file_type, title, metadata FROM documents"
)


class Repository:
    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    # --- collections ---------------------------------------------------------

    def add_collection(self, root: str) -> Collection:
        """Register a root. Stored as given; callers normalize the path first."""
        try:
            with transaction(self._connection):
                cursor = self._connection.execute(
                    "INSERT INTO collections(root) VALUES (?)", (root,)
                )
        except sqlite3.IntegrityError as exc:
            raise AlreadyExistsError(f"collection root already registered: {root}") from exc
        assert cursor.lastrowid is not None
        return Collection(cursor.lastrowid, root)

    def get_collection(self, collection_id: int) -> Collection:
        row = self._connection.execute(
            "SELECT id, root FROM collections WHERE id = ?", (collection_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"collection {collection_id} does not exist")
        return Collection(*row)

    def find_collection(self, root: str) -> Collection | None:
        row = self._connection.execute(
            "SELECT id, root FROM collections WHERE root = ?", (root,)
        ).fetchone()
        return Collection(*row) if row else None

    def list_collections(self) -> list[Collection]:
        rows = self._connection.execute("SELECT id, root FROM collections ORDER BY id")
        return [Collection(*row) for row in rows]

    # --- files ---------------------------------------------------------------

    def list_files(self, collection_id: int) -> list[FileRecord]:
        """Every file row of a collection, ordered by path."""
        rows = self._connection.execute(
            f"SELECT {_FILE_COLUMNS} WHERE f.collection_id = ? ORDER BY f.path",
            (collection_id,),
        )
        return [FileRecord(*row) for row in rows]

    def get_file(self, collection_id: int, path: str) -> FileRecord | None:
        row = self._connection.execute(
            f"SELECT {_FILE_COLUMNS} WHERE f.collection_id = ? AND f.path = ?",
            (collection_id, path),
        ).fetchone()
        return FileRecord(*row) if row else None

    def put_file(
        self,
        collection_id: int,
        path: str,
        *,
        size: int | None,
        mtime_ns: int | None,
        status: str,
        error: str | None = None,
        document_id: int | None = None,
    ) -> FileRecord:
        """Insert or update the file at (collection, path), replacing every column.

        Use document_id to link (relink) the file to a document, or None to
        unlink it. Raises NotFoundError for an unknown collection or document.
        """
        if not status:
            raise ValueError("file status must be a non-empty string")
        try:
            with transaction(self._connection):
                if document_id is not None:
                    owner = self._connection.execute(
                        "SELECT collection_id FROM documents WHERE id = ?", (document_id,)
                    ).fetchone()
                    if owner is None:
                        raise NotFoundError(f"document {document_id} does not exist")
                    if owner[0] != collection_id:
                        raise ValueError(
                            f"document {document_id} belongs to collection {owner[0]}, "
                            f"not {collection_id}"
                        )
                self._connection.execute(
                    "INSERT INTO files(collection_id, path, size, mtime_ns, status, error, "
                    "document_id) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(collection_id, path) DO UPDATE SET size = excluded.size, "
                    "mtime_ns = excluded.mtime_ns, status = excluded.status, "
                    "error = excluded.error, document_id = excluded.document_id",
                    (collection_id, path, size, mtime_ns, status, error, document_id),
                )
        except sqlite3.IntegrityError as exc:
            raise NotFoundError(f"collection {collection_id} does not exist") from exc
        record = self.get_file(collection_id, path)
        assert record is not None
        return record

    def delete_files(self, collection_id: int, paths: Iterable[str]) -> int:
        """Delete file rows by path. Returns how many were deleted."""
        path_list = list(paths)
        deleted = 0
        with transaction(self._connection):
            for chunk in batches(self._connection, path_list):
                cursor = self._connection.execute(
                    f"DELETE FROM files WHERE collection_id = ? "
                    f"AND path IN ({placeholders(len(chunk))})",
                    (collection_id, *chunk),
                )
                deleted += cursor.rowcount
        return deleted

    # --- documents -----------------------------------------------------------

    def find_document(self, collection_id: int, content_hash: str) -> DocumentRecord | None:
        row = self._connection.execute(
            f"SELECT {_DOCUMENT_COLUMNS} WHERE collection_id = ? AND content_hash = ?",
            (collection_id, content_hash),
        ).fetchone()
        return _document(row) if row else None

    def get_document(self, document_id: int) -> DocumentRecord:
        row = self._connection.execute(
            f"SELECT {_DOCUMENT_COLUMNS} WHERE id = ?", (document_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"document {document_id} does not exist")
        return _document(row)

    def get_documents(self, document_ids: Sequence[int]) -> dict[int, DocumentRecord]:
        """Documents by id. Unknown ids are left out."""
        result: dict[int, DocumentRecord] = {}
        for chunk in batches(self._connection, sorted(set(document_ids))):
            rows = self._connection.execute(
                f"SELECT {_DOCUMENT_COLUMNS} WHERE id IN ({placeholders(len(chunk))})",
                tuple(chunk),
            )
            for row in rows:
                result[row[0]] = _document(row)
        return result

    def document_paths(self, document_ids: Sequence[int]) -> dict[int, list[str]]:
        """Paths of the files linked to each document, sorted. Every id is a key."""
        unique = sorted(set(document_ids))
        result: dict[int, list[str]] = {document_id: [] for document_id in unique}
        for chunk in batches(self._connection, unique):
            rows = self._connection.execute(
                f"SELECT document_id, path FROM files "
                f"WHERE document_id IN ({placeholders(len(chunk))}) ORDER BY path",
                tuple(chunk),
            )
            for document_id, path in rows:
                result[document_id].append(path)
        return result

    def count_units(self, document_id: int) -> int:
        return int(
            self._connection.execute(
                "SELECT COUNT(*) FROM units WHERE document_id = ?", (document_id,)
            ).fetchone()[0]
        )

    def delete_unreferenced_documents(self, collection_id: int) -> int:
        """Delete documents of the collection that no file links to.

        Also removes their units, text, postings and now-unused terms.
        Returns the number of documents deleted.
        """
        with transaction(self._connection):
            ids = [
                row[0]
                for row in self._connection.execute(
                    "SELECT id FROM documents WHERE collection_id = ? AND id NOT IN "
                    "(SELECT document_id FROM files WHERE collection_id = ? "
                    "AND document_id IS NOT NULL)",
                    (collection_id, collection_id),
                )
            ]
            return delete_documents(self._connection, ids)

    # --- units ---------------------------------------------------------------

    def get_units(self, unit_ids: Sequence[int]) -> dict[int, UnitRecord]:
        """Units by id. Unknown ids are left out."""
        result: dict[int, UnitRecord] = {}
        for chunk in batches(self._connection, sorted(set(unit_ids))):
            rows = self._connection.execute(
                f"SELECT id, document_id, number, kind FROM units "
                f"WHERE id IN ({placeholders(len(chunk))})",
                tuple(chunk),
            )
            for row in rows:
                result[row[0]] = UnitRecord(*row)
        return result

    def find_unit(self, document_id: int, number: int) -> UnitRecord | None:
        """The unit with this page or slide number (the first, if numbers repeat)."""
        row = self._connection.execute(
            "SELECT id, document_id, number, kind FROM units "
            "WHERE document_id = ? AND number = ? ORDER BY id LIMIT 1",
            (document_id, number),
        ).fetchone()
        return UnitRecord(*row) if row else None

    def unit_texts(self, unit_ids: Sequence[int]) -> dict[int, dict[FieldName, str]]:
        """Stored text of every field for each existing unit; "" when not stored."""
        result: dict[int, dict[FieldName, str]] = {}
        for unit_id in self.get_units(unit_ids):
            result[unit_id] = dict.fromkeys(ALL_FIELDS, "")
        for chunk in batches(self._connection, sorted(result)):
            rows = self._connection.execute(
                f"SELECT unit_id, field, text FROM unit_fields "
                f"WHERE unit_id IN ({placeholders(len(chunk))})",
                tuple(chunk),
            )
            for unit_id, field, text in rows:
                result[unit_id][cast(FieldName, field)] = text
        return result


def _document(row: tuple[object, ...]) -> DocumentRecord:
    document_id, collection_id, content_hash, fingerprint, file_type, title, metadata = row
    return DocumentRecord(
        id=cast(int, document_id),
        collection_id=cast(int, collection_id),
        content_hash=cast(str, content_hash),
        fingerprint=cast(str, fingerprint),
        file_type=cast(str, file_type),
        title=cast(str, title),
        metadata=json.loads(cast(str, metadata)),
    )
