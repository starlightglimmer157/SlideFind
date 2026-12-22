from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from slidefind.models import CorpusStats, FieldName, Posting, Space

PostingKey = tuple[int, str, Space]


@dataclass
class FakeIndexReader:
    """In-memory IndexReader for ranking and search tests."""

    stats_by_collection: Mapping[int, CorpusStats]
    postings_by_key: Mapping[PostingKey, Sequence[Posting]] = field(default_factory=dict)
    lengths_by_unit: Mapping[int, Mapping[FieldName, int]] = field(default_factory=dict)

    def stats(self, collection_id: int) -> CorpusStats:
        return self.stats_by_collection[collection_id]

    def postings(self, collection_id: int, term: str, space: Space) -> list[Posting]:
        return list(self.postings_by_key.get((collection_id, term, space), ()))

    def field_lengths(
        self, unit_ids: Sequence[int]
    ) -> Mapping[int, Mapping[FieldName, int]]:
        return {
            unit_id: self.lengths_by_unit[unit_id]
            for unit_id in unit_ids
            if unit_id in self.lengths_by_unit
        }
