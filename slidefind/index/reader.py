"""IndexReader over SQLite. Returns statistics and postings; never scores."""

import sqlite3
from collections.abc import Mapping, Sequence
from typing import cast, get_args

from slidefind.models import CorpusStats, FieldName, Posting, Space

from .codec import decode_positions
from .connection import batches, placeholders

ALL_FIELDS: tuple[FieldName, ...] = get_args(FieldName)


class SqliteIndexReader:
    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection

    def stats(self, collection_id: int) -> CorpusStats:
        """Unit count and average length per field over all units in the collection.

        A unit without a stored field counts as length 0 for that field, so the
        average is (sum of lengths) / (number of units). Every field is present
        in the result; an empty collection gives 0 units and 0.0 averages.
        Identical files share one document, so their units are counted once.
        """
        connection = self._connection
        unit_count = connection.execute(
            "SELECT COUNT(*) FROM units u JOIN documents d ON d.id = u.document_id "
            "WHERE d.collection_id = ?",
            (collection_id,),
        ).fetchone()[0]
        totals = dict(
            connection.execute(
                "SELECT uf.field, SUM(uf.length) FROM unit_fields uf "
                "JOIN units u ON u.id = uf.unit_id JOIN documents d ON d.id = u.document_id "
                "WHERE d.collection_id = ? GROUP BY uf.field",
                (collection_id,),
            ).fetchall()
        )
        average: dict[FieldName, float] = {
            field: (totals.get(field, 0) / unit_count if unit_count else 0.0)
            for field in ALL_FIELDS
        }
        return CorpusStats(unit_count=unit_count, avg_field_len=average)

    def postings(self, collection_id: int, term: str, space: Space) -> list[Posting]:
        """All postings of one term in one collection, ordered by unit id then field.

        Document frequency is not stored; callers derive it from these postings.
        """
        rows = self._connection.execute(
            "SELECT p.unit_id, p.field, p.positions FROM terms t "
            "JOIN postings p ON p.term_id = t.id "
            "JOIN units u ON u.id = p.unit_id "
            "JOIN documents d ON d.id = u.document_id "
            "WHERE t.space = ? AND t.term = ? AND d.collection_id = ? "
            "ORDER BY p.unit_id, p.field",
            (space, term, collection_id),
        )
        return [
            Posting(unit_id=unit_id, field=cast(FieldName, field), positions=decode_positions(blob))
            for unit_id, field, blob in rows
        ]

    def field_lengths(self, unit_ids: Sequence[int]) -> Mapping[int, Mapping[FieldName, int]]:
        """Length of every field for each requested unit that exists.

        Fields without a stored row have length 0. Unknown unit ids are left
        out of the result. Any number of ids is accepted; queries are batched
        under SQLite's parameter limit.
        """
        connection = self._connection
        unique = sorted(set(unit_ids))
        result: dict[int, dict[FieldName, int]] = {}
        for chunk in batches(connection, unique):
            marks = placeholders(len(chunk))
            for (unit_id,) in connection.execute(
                f"SELECT id FROM units WHERE id IN ({marks})", tuple(chunk)
            ):
                result[unit_id] = dict.fromkeys(ALL_FIELDS, 0)
            for unit_id, field, length in connection.execute(
                f"SELECT unit_id, field, length FROM unit_fields WHERE unit_id IN ({marks})",
                tuple(chunk),
            ):
                result[unit_id][cast(FieldName, field)] = length
        return result
