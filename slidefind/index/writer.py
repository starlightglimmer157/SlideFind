"""IndexWriter: one transaction per document."""

import json
import sqlite3
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import get_args

from slidefind.models import Analyzer, FieldName, ParsedDocument, Space

from .codec import encode_positions
from .connection import NotFoundError, batches, placeholders, transaction

FIELD_NAMES: frozenset[str] = frozenset(get_args(FieldName))
SPACES: tuple[Space, ...] = ("exact", "stem")
FINGERPRINT_SEPARATOR = "+"


def make_fingerprint(parser_version: str, analyzer_version: str) -> str:
    """The document fingerprint: parser version + analyzer version (SPEC)."""
    return f"{parser_version}{FINGERPRINT_SEPARATOR}{analyzer_version}"


# (space, term) -> {(field, unit index): positions}
_TermPostings = dict[tuple[Space, str], dict[tuple[FieldName, int], set[int]]]


class SqliteIndexWriter:
    """Writes documents, their units, field text and postings.

    ``parser_versions`` maps a ParsedDocument.file_type ("pdf", "pptx") to the
    version of the parser that produced it. The IndexWriter protocol has no
    fingerprint argument, so the writer builds the fingerprint from this map
    and ``analyzer.version``.
    """

    def __init__(self, connection: sqlite3.Connection, parser_versions: Mapping[str, str]):
        self._connection = connection
        self._parser_versions = dict(parser_versions)

    def fingerprint_for(self, doc: ParsedDocument, analyzer: Analyzer) -> str:
        try:
            parser_version = self._parser_versions[doc.file_type]
        except KeyError:
            raise ValueError(
                f"no parser version configured for file type {doc.file_type!r}"
            ) from None
        return make_fingerprint(parser_version, analyzer.version)

    def upsert_document(
        self,
        collection_id: int,
        content_hash: str,
        doc: ParsedDocument,
        analyzer: Analyzer,
    ) -> int:
        """Insert or replace the document with this hash in this collection.

        The whole document is written in one transaction: on any error the
        previous version (or nothing) remains. A replaced document keeps its
        id, so files linked to it stay linked. Returns the document id.
        """
        fingerprint = self.fingerprint_for(doc, analyzer)
        # Analyze before touching the database, so a failing analyzer cannot
        # leave a half-written document and the write lock is held briefly.
        lengths, term_postings = _analyze(doc, analyzer)
        metadata = json.dumps(dict(doc.metadata), ensure_ascii=False, sort_keys=True)

        connection = self._connection
        with transaction(connection):
            row = connection.execute(
                "SELECT id FROM documents WHERE collection_id = ? AND content_hash = ?",
                (collection_id, content_hash),
            ).fetchone()
            stale_terms: list[int] = []
            if row is None:
                try:
                    cursor = connection.execute(
                        "INSERT INTO documents(collection_id, content_hash, fingerprint, "
                        "file_type, title, metadata) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            collection_id,
                            content_hash,
                            fingerprint,
                            doc.file_type,
                            doc.title,
                            metadata,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise NotFoundError(f"collection {collection_id} does not exist") from exc
                assert cursor.lastrowid is not None
                document_id = cursor.lastrowid
            else:
                document_id = int(row[0])
                stale_terms = term_ids_of_documents(connection, [document_id])
                connection.execute(
                    "UPDATE documents SET fingerprint = ?, file_type = ?, title = ?, "
                    "metadata = ? WHERE id = ?",
                    (fingerprint, doc.file_type, doc.title, metadata, document_id),
                )
                # Cascades to unit_fields and postings.
                connection.execute("DELETE FROM units WHERE document_id = ?", (document_id,))

            unit_ids = [
                _insert_unit(connection, document_id, unit.number, unit.kind) for unit in doc.units
            ]
            connection.executemany(
                "INSERT INTO unit_fields(unit_id, field, text, length) VALUES (?, ?, ?, ?)",
                [
                    (unit_ids[index], field, text, lengths[(index, field)])
                    for index, unit in enumerate(doc.units)
                    for field, text in unit.fields.items()
                    if text
                ],
            )
            term_ids = _term_ids(connection, list(term_postings))
            connection.executemany(
                "INSERT INTO postings(term_id, unit_id, field, positions) VALUES (?, ?, ?, ?)",
                [
                    (term_ids[key], unit_ids[index], field, encode_positions(sorted(positions)))
                    for key, by_unit in term_postings.items()
                    for (field, index), positions in by_unit.items()
                ],
            )
            delete_unused_terms(connection, stale_terms)
        return document_id

    def delete_document(self, document_id: int) -> None:
        """Delete a document with its units, text and postings.

        Files linked to it are kept with ``document_id`` set to NULL (schema
        ON DELETE SET NULL). Terms left without postings are removed. Deleting
        a document that does not exist does nothing.
        """
        with transaction(self._connection):
            delete_documents(self._connection, [document_id])


def _analyze(
    doc: ParsedDocument, analyzer: Analyzer
) -> tuple[dict[tuple[int, str], int], _TermPostings]:
    lengths: dict[tuple[int, str], int] = {}
    term_postings: _TermPostings = defaultdict(lambda: defaultdict(set))
    for index, unit in enumerate(doc.units):
        for field, text in unit.fields.items():
            if field not in FIELD_NAMES:
                raise ValueError(
                    f"unit {unit.number} has unknown field {field!r}; "
                    f"expected one of {sorted(FIELD_NAMES)}"
                )
            tokens = analyzer.analyze(text) if text else []
            # Length counts word positions, not extra compound tokens that
            # share a position with their first part.
            lengths[(index, field)] = len({token.position for token in tokens})
            for token in tokens:
                term_postings[("exact", token.exact)][(field, index)].add(token.position)
                term_postings[("stem", token.stem)][(field, index)].add(token.position)
    return lengths, term_postings


def _insert_unit(connection: sqlite3.Connection, document_id: int, number: int, kind: str) -> int:
    cursor = connection.execute(
        "INSERT INTO units(document_id, number, kind) VALUES (?, ?, ?)",
        (document_id, number, kind),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _term_ids(
    connection: sqlite3.Connection, keys: Sequence[tuple[Space, str]]
) -> dict[tuple[Space, str], int]:
    """Get or create term ids for (space, term) pairs."""
    connection.executemany("INSERT OR IGNORE INTO terms(space, term) VALUES (?, ?)", keys)
    ids: dict[tuple[Space, str], int] = {}
    for space in SPACES:
        terms = [term for key_space, term in keys if key_space == space]
        for chunk in batches(connection, terms):
            rows = connection.execute(
                "SELECT term, id FROM terms "
                f"WHERE space = ? AND term IN ({placeholders(len(chunk))})",
                (space, *chunk),
            )
            for term, term_id in rows:
                ids[(space, term)] = term_id
    return ids


def term_ids_of_documents(connection: sqlite3.Connection, document_ids: Sequence[int]) -> list[int]:
    found: set[int] = set()
    for chunk in batches(connection, document_ids):
        rows = connection.execute(
            "SELECT DISTINCT p.term_id FROM postings p JOIN units u ON u.id = p.unit_id "
            f"WHERE u.document_id IN ({placeholders(len(chunk))})",
            tuple(chunk),
        )
        found.update(row[0] for row in rows)
    return sorted(found)


def delete_unused_terms(connection: sqlite3.Connection, term_ids: Sequence[int]) -> None:
    """Delete the given terms if no posting refers to them any more."""
    for chunk in batches(connection, term_ids):
        connection.execute(
            f"DELETE FROM terms WHERE id IN ({placeholders(len(chunk))}) "
            "AND NOT EXISTS (SELECT 1 FROM postings WHERE postings.term_id = terms.id)",
            tuple(chunk),
        )


def delete_documents(connection: sqlite3.Connection, document_ids: Sequence[int]) -> int:
    """Delete documents (cascading to units, fields, postings) and unused terms.

    Must run inside a transaction. Returns the number of documents deleted.
    """
    stale_terms = term_ids_of_documents(connection, document_ids)
    deleted = 0
    for chunk in batches(connection, document_ids):
        cursor = connection.execute(
            f"DELETE FROM documents WHERE id IN ({placeholders(len(chunk))})", tuple(chunk)
        )
        deleted += cursor.rowcount
    delete_unused_terms(connection, stale_terms)
    return deleted
