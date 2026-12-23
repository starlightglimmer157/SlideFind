"""rank_terms through the B0 in-memory IndexReader fake (no SQL)."""

import pytest

from slidefind.models import CorpusStats, FieldName, Posting
from slidefind.ranking import BM25, BM25F, rank_terms
from tests.fakes import FakeIndexReader

TOLERANCE = 1e-12


def body(length: int) -> dict[FieldName, int]:
    return {"doc_title": 0, "title": 0, "body": length, "notes": 0}


def spec_reader() -> FakeIndexReader:
    """SPEC fixture in collection 1, plus an unrelated collection 2."""
    spec = CorpusStats(3, {"doc_title": 0.0, "title": 0.0, "body": 3.0, "notes": 0.0})
    return FakeIndexReader(
        stats_by_collection={1: spec, 2: CorpusStats(1, {"body": 1.0})},
        postings_by_key={
            (1, "apple", "stem"): [Posting(1, "body", (0, 2))],
            (1, "banana", "stem"): [Posting(1, "body", (1,)), Posting(2, "body", (0,))],
            (1, "cherry", "stem"): [Posting(2, "body", (1,)), Posting(3, "body", (0, 1, 2))],
            (1, "date", "stem"): [Posting(3, "body", (3,))],
            # Exact space differs: "apples" was written in one unit.
            (1, "apple", "exact"): [],
            (1, "apples", "exact"): [Posting(1, "body", (0,))],
            (2, "apple", "stem"): [Posting(10, "body", (0,))],
        },
        lengths_by_unit={1: body(3), 2: body(2), 3: body(4), 10: body(1)},
    )


def test_spec_fixture_through_the_fake_reader() -> None:
    reader = spec_reader()
    apple = rank_terms(reader, BM25(), 1, ["apple"], "stem")
    banana = rank_terms(reader, BM25(), 1, ["banana"], "stem")

    assert [(u.unit_id, round(u.score, 4)) for u in apple] == [(1, 0.6130)]
    assert [(u.unit_id, round(u.score, 4)) for u in banana] == [(2, 0.2474), (1, 0.2136)]


def test_exact_and_stem_spaces_are_read_separately() -> None:
    reader = spec_reader()

    assert [u.unit_id for u in rank_terms(reader, BM25F(), 1, ["apple"], "stem")] == [1]
    assert rank_terms(reader, BM25F(), 1, ["apple"], "exact") == []
    assert [u.unit_id for u in rank_terms(reader, BM25F(), 1, ["apples"], "exact")] == [1]


def test_repeated_and_empty_query_terms_count_once() -> None:
    reader = spec_reader()
    once = rank_terms(reader, BM25(), 1, ["apple", "banana"], "stem")
    repeated = rank_terms(reader, BM25(), 1, ["apple", "", "banana", "apple", "apple"], "stem")

    assert repeated == once
    d1 = next(u for u in repeated if u.unit_id == 1)
    assert [t.term for t in d1.terms] == ["apple", "banana"]
    assert d1.score == pytest.approx(0.8266562964258451, abs=TOLERANCE)


def test_statistics_are_per_collection() -> None:
    result = rank_terms(spec_reader(), BM25(), 2, ["apple"], "stem")
    # Collection 2: N = 1, df = 1 -> idf = ln(1 + 0.5/1.5)
    assert [u.unit_id for u in result] == [10]
    assert result[0].terms[0].idf == pytest.approx(0.28768207245178085, abs=TOLERANCE)


def test_empty_queries_and_absent_terms_return_nothing() -> None:
    reader = spec_reader()
    assert rank_terms(reader, BM25F(), 1, [], "stem") == []
    assert rank_terms(reader, BM25F(), 1, ["", ""], "stem") == []
    assert rank_terms(reader, BM25F(), 1, ["absent"], "stem") == []


def test_empty_corpus() -> None:
    empty = FakeIndexReader(
        stats_by_collection={1: CorpusStats(0, dict.fromkeys(("doc_title", "title", "body",
                                                              "notes"), 0.0))}
    )
    assert rank_terms(empty, BM25F(), 1, ["anything"], "stem") == []
