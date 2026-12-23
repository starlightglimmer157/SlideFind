"""Baselines against hand-calculated values (never computed by the rankers)."""

from math import fsum, log, sqrt

import pytest

from slidefind.models import CorpusStats, FieldName, Posting, Ranker
from slidefind.ranking import TermOverlap, TfIdfCosine, unit_vector_norm

TOLERANCE = 1e-12
STATS = CorpusStats(4, {"doc_title": 0.0, "title": 2.0, "body": 5.0, "notes": 1.0})


def p(unit_id: int, field: FieldName, tf: int) -> Posting:
    return Posting(unit_id, field, tuple(range(tf)))


# --- term overlap ------------------------------------------------------------------------


def test_term_overlap_counts_distinct_terms() -> None:
    result = TermOverlap().rank(
        STATS,
        {
            "a": [p(1, "body", 5), p(1, "title", 2), p(2, "body", 1)],
            "b": [p(2, "notes", 1), p(3, "body", 1)],
            "c": [p(2, "body", 9)],
        },
        {},
    )
    assert [(unit.unit_id, unit.score) for unit in result] == [(2, 3.0), (1, 1.0), (3, 1.0)]
    unit1 = result[1]
    assert [(t.term, t.idf, t.weighted_tf, t.score) for t in unit1.terms] == [("a", 1.0, 7.0, 1.0)]


def test_term_overlap_respects_fields() -> None:
    result = TermOverlap(fields=["body"]).rank(
        STATS, {"a": [p(1, "title", 1), p(2, "body", 1)]}, {}
    )
    assert [unit.unit_id for unit in result] == [2]
    with pytest.raises(ValueError, match="unknown field"):
        TermOverlap(fields=["summary"])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="at least one field"):
        TermOverlap(fields=[])


# --- TF-IDF cosine --------------------------------------------------------------------


def test_unit_vector_norm() -> None:
    # tf 2, 1, 1 -> sqrt((1 + ln 2)^2 + 1 + 1)
    assert unit_vector_norm([2, 1, 1]) == pytest.approx(2.2060705734491117, abs=TOLERANCE)
    assert unit_vector_norm([3, 1]) == pytest.approx(2.3246878367102974, abs=TOLERANCE)
    assert unit_vector_norm([1]) == 1.0
    assert unit_vector_norm([0, 4]) == pytest.approx(1 + log(4), abs=TOLERANCE)
    assert unit_vector_norm([]) == 0.0


# N = 4. Unit 1: apple tf 2, banana tf 1, kiwi tf 1. Unit 2: banana tf 3, plum tf 1.
# Query apple (df 1, idf ln 4), banana (df 2, idf ln 2); |q| = sqrt(ln4^2 + ln2^2).
NORMS = {1: 2.2060705734491117, 2: 2.3246878367102974}
QUERY = {"apple": [p(1, "body", 2)], "banana": [p(1, "body", 1), p(2, "body", 3)]}


def test_tfidf_cosine_fixture() -> None:
    result = TfIdfCosine(NORMS).rank(STATS, QUERY, {})
    query_norm = sqrt(log(4) ** 2 + log(2) ** 2)

    assert query_norm == pytest.approx(1.5499242141443583, abs=TOLERANCE)
    assert [unit.unit_id for unit in result] == [1, 2]
    unit1, unit2 = result
    assert unit1.score == pytest.approx(0.8891875426680979, abs=TOLERANCE)
    assert [t.term for t in unit1.terms] == ["apple", "banana"]
    assert unit1.terms[0].score == pytest.approx(0.6864680100827212, abs=TOLERANCE)
    assert unit1.terms[1].score == pytest.approx(0.20271953258537673, abs=TOLERANCE)
    assert unit1.terms[0].idf == pytest.approx(log(4), abs=TOLERANCE)
    assert unit1.terms[0].weighted_tf == pytest.approx(1 + log(2), abs=TOLERANCE)
    assert unit2.score == pytest.approx(0.4037221395298333, abs=TOLERANCE)
    assert unit2.terms[0].weighted_tf == pytest.approx(1 + log(3), abs=TOLERANCE)
    for unit in result:
        assert unit.score == fsum(t.score for t in unit.terms)


def test_tfidf_term_in_every_unit_adds_nothing() -> None:
    every = {"common": [p(n, "body", 1) for n in range(1, 5)]}
    result = TfIdfCosine(dict.fromkeys(range(1, 5), 1.0)).rank(STATS, every, {})
    assert [unit.score for unit in result] == [0.0, 0.0, 0.0, 0.0]
    assert [unit.unit_id for unit in result] == [1, 2, 3, 4]


def test_tfidf_sums_tf_over_its_fields() -> None:
    result = TfIdfCosine({1: 1.0}, fields=["title", "body"]).rank(
        STATS, {"a": [p(1, "title", 1), p(1, "body", 2), p(1, "notes", 50)]}, {}
    )
    assert result[0].terms[0].weighted_tf == pytest.approx(1 + log(3), abs=TOLERANCE)


def test_tfidf_requires_norms_and_handles_empty_input() -> None:
    with pytest.raises(ValueError, match="no positive vector norm given for unit 2"):
        TfIdfCosine({1: 1.0}).rank(STATS, QUERY, {})
    assert TfIdfCosine({}).rank(STATS, {}, {}) == []
    assert TfIdfCosine({}).rank(STATS, {"absent": []}, {}) == []


def test_baselines_satisfy_the_frozen_protocol() -> None:
    rankers: list[Ranker] = [TermOverlap(), TfIdfCosine(NORMS)]
    assert all(r.rank(STATS, {}, {}) == [] for r in rankers)
