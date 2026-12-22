from slidefind.models import CorpusStats, IndexReader, Posting
from tests.fakes import FakeIndexReader


def accepts_index_reader(reader: IndexReader) -> IndexReader:
    return reader


def test_fake_index_reader_satisfies_protocol() -> None:
    stats = CorpusStats(unit_count=1, avg_field_len={"body": 3.0})
    posting = Posting(unit_id=7, field="body", positions=(0, 2))
    fake = FakeIndexReader(
        stats_by_collection={1: stats},
        postings_by_key={(1, "apple", "stem"): [posting]},
        lengths_by_unit={7: {"body": 3}, 8: {"body": 2}},
    )
    reader = accepts_index_reader(fake)

    assert reader.stats(1) == stats
    assert reader.postings(1, "apple", "stem") == [posting]
    assert reader.postings(1, "missing", "stem") == []
    assert reader.field_lengths([8, 7, 999]) == {
        8: {"body": 2},
        7: {"body": 3},
    }
