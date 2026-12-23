"""BM25F and BM25 against hand-calculated values.

Expected numbers were computed by hand from the SPEC formula (see the
comments), never by calling the ranker. Abbreviations: N = unit count,
df = document frequency, norm = 1 - b + b * len / avglen.
"""

import ast
import math
from collections.abc import Mapping
from math import fsum, isfinite, log
from pathlib import Path

import pytest

import slidefind.ranking as ranking_package
from slidefind.models import CorpusStats, FieldName, Posting, Ranker, ScoredUnit, TermScore
from slidefind.ranking import BM25, BM25F, DEFAULT_FIELD_WEIGHTS, bm25_idf

TOLERANCE = 1e-12


def p(unit_id: int, field: FieldName, tf: int, start: int = 0) -> Posting:
    """A posting with ``tf`` consecutive positions."""
    return Posting(unit_id, field, tuple(range(start, start + tf)))


def stats(n: int, **averages: float) -> CorpusStats:
    avg: dict[FieldName, float] = {"doc_title": 0.0, "title": 0.0, "body": 0.0, "notes": 0.0}
    avg.update(averages)  # type: ignore[arg-type]  # keyword names are field names
    return CorpusStats(unit_count=n, avg_field_len=avg)


def body(length: int) -> Mapping[FieldName, int]:
    return {"doc_title": 0, "title": 0, "body": length, "notes": 0}


def scores(result: list[ScoredUnit]) -> dict[int, float]:
    return {unit.unit_id: unit.score for unit in result}


# SPEC fixture (body only): D1 apple banana apple, D2 banana cherry,
# D3 cherry cherry cherry date. N = 3, average body length 3.
SPEC_STATS = stats(3, body=3.0)
SPEC_POSTINGS: dict[str, list[Posting]] = {
    "apple": [p(1, "body", 2)],
    "banana": [p(1, "body", 1), p(2, "body", 1)],
    "cherry": [p(2, "body", 1), p(3, "body", 3)],
    "date": [p(3, "body", 1)],
}
SPEC_LENGTHS = {1: body(3), 2: body(2), 3: body(4)}


def spec_rank(ranker: Ranker, *terms: str) -> list[ScoredUnit]:
    return ranker.rank(SPEC_STATS, {t: SPEC_POSTINGS[t] for t in terms}, SPEC_LENGTHS)


# --- SPEC fixture ---------------------------------------------------------------------


@pytest.mark.parametrize("ranker", [BM25(), BM25F()], ids=["BM25", "BM25F"])
def test_spec_fixture_to_four_decimals(ranker: Ranker) -> None:
    apple = scores(spec_rank(ranker, "apple"))
    banana = scores(spec_rank(ranker, "banana"))

    assert round(apple[1], 4) == 0.6130
    assert round(banana[2], 4) == 0.2474
    assert round(banana[1], 4) == 0.2136


def test_spec_fixture_full_precision_and_explanation() -> None:
    # apple, D1: df=1, idf = ln(1 + 2.5/1.5) = ln(8/3); tf=2, len=avg -> norm 1, wtf = 2
    #            score = ln(8/3) * 2 / 3.2
    # banana, D2: df=2, idf = ln(1.6); tf=1, len=2 -> norm 0.75, wtf = 4/3
    # banana, D1: tf=1, len=3 -> wtf = 1
    apple = spec_rank(BM25(), "apple")
    banana = spec_rank(BM25(), "banana")

    assert len(apple) == 1 and apple[0].unit_id == 1
    (explanation,) = apple[0].terms
    assert isinstance(explanation, TermScore)
    assert explanation.term == "apple"
    assert explanation.idf == pytest.approx(log(8 / 3), abs=TOLERANCE)
    assert explanation.weighted_tf == pytest.approx(2.0, abs=TOLERANCE)
    assert explanation.score == apple[0].score
    assert apple[0].score == pytest.approx(log(8 / 3) * 2 / 3.2, abs=TOLERANCE)
    assert apple[0].score == pytest.approx(0.613018283132329, abs=TOLERANCE)
    assert apple[0].terms[0].idf == pytest.approx(0.9808292530117263, abs=TOLERANCE)
    assert [u.unit_id for u in banana] == [2, 1]
    assert banana[0].score == pytest.approx(0.2473703311819661, abs=TOLERANCE)
    assert banana[0].terms[0].weighted_tf == pytest.approx(4 / 3, abs=TOLERANCE)
    assert banana[1].score == pytest.approx(0.2136380132935162, abs=TOLERANCE)
    assert banana[0].terms[0].idf == pytest.approx(log(1.6), abs=TOLERANCE)


def test_multi_term_query_sums_contributions() -> None:
    # D1 = apple (0.613018283132329) + banana (0.2136380132935162)
    result = spec_rank(BM25(), "apple", "banana")
    d1 = next(unit for unit in result if unit.unit_id == 1)

    assert d1.score == pytest.approx(0.8266562964258451, abs=TOLERANCE)
    assert [term.term for term in d1.terms] == ["apple", "banana"]
    assert d1.score == fsum(term.score for term in d1.terms)
    assert [u.unit_id for u in result] == [1, 2]


# --- fields ---------------------------------------------------------------------------


MULTI_STATS = stats(4, title=2.0, body=10.0, notes=5.0)  # doc_title average 0
MULTI_POSTINGS = {
    "graph": [
        p(1, "title", 1),
        p(1, "body", 2),
        p(2, "body", 1),
        p(3, "notes", 3),
        p(1, "doc_title", 1),  # doc_title average is 0: ignored
    ]
}
MULTI_LENGTHS: dict[int, Mapping[FieldName, int]] = {
    1: {"doc_title": 1, "title": 2, "body": 10, "notes": 0},
    2: {"doc_title": 0, "title": 0, "body": 5, "notes": 0},
    3: {"doc_title": 0, "title": 0, "body": 0, "notes": 6},
}


def test_multi_field_fixture() -> None:
    # df = 3 (unit 1 counted once): idf = ln(1 + 1.5/3.5) = ln(10/7)
    # u1: title 2.5*1/1 + body 1.0*2/1          = 4.5
    # u2: body 1.0*1/(0.25 + 0.75*0.5)           = 1.6
    # u3: notes 0.7*3/(0.25 + 0.75*1.2)          = 2.1/1.15
    result = BM25F().rank(MULTI_STATS, MULTI_POSTINGS, MULTI_LENGTHS)

    assert [unit.unit_id for unit in result] == [1, 3, 2]
    by_id = {unit.unit_id: unit for unit in result}
    for unit in result:
        assert unit.terms[0].idf == pytest.approx(log(10 / 7), abs=TOLERANCE)
        assert unit.terms[0].idf == pytest.approx(0.3566749439387324, abs=TOLERANCE)
    assert by_id[1].terms[0].weighted_tf == pytest.approx(4.5, abs=TOLERANCE)
    assert by_id[2].terms[0].weighted_tf == pytest.approx(1.6, abs=TOLERANCE)
    assert by_id[3].terms[0].weighted_tf == pytest.approx(2.1 / 1.15, abs=TOLERANCE)
    assert by_id[1].score == pytest.approx(0.281585482056894, abs=TOLERANCE)
    assert by_id[2].score == pytest.approx(0.2038142536792757, abs=TOLERANCE)
    assert by_id[3].score == pytest.approx(0.21523487996302818, abs=TOLERANCE)


def test_a_unit_counts_once_in_df_across_fields() -> None:
    # Unit 1 matches in three fields, unit 2 in one: df = 2, not 4.
    result = BM25F().rank(
        stats(5, title=2.0, body=2.0, notes=2.0),
        {"x": [p(1, "title", 1), p(1, "body", 1), p(1, "notes", 1), p(2, "body", 1)]},
        {1: {"title": 2, "body": 2, "notes": 2}, 2: {"body": 2}},
    )
    # df = 2, N = 5: ln(1 + 3.5/2.5) = ln(2.4)
    assert all(unit.terms[0].idf == pytest.approx(log(2.4), abs=TOLERANCE) for unit in result)


def test_zero_average_fields_are_skipped() -> None:
    only_in_empty_field = BM25F().rank(
        MULTI_STATS, {"t": [p(1, "doc_title", 1)]}, MULTI_LENGTHS
    )
    assert only_in_empty_field == []

    missing_average = BM25F().rank(
        CorpusStats(2, {"body": 3.0}), {"t": [p(1, "body", 1), p(1, "title", 1)]},
        {1: {"body": 3}},
    )
    # title has no average at all: skipped, and its missing length is not needed.
    assert [unit.unit_id for unit in missing_average] == [1]


def test_field_weights_scale_weighted_tf() -> None:
    same_stats = stats(10, title=4.0, body=4.0, notes=4.0, doc_title=4.0)
    lengths = {n: dict.fromkeys(("doc_title", "title", "body", "notes"), 4) for n in range(1, 5)}
    result = BM25F().rank(
        same_stats,
        {"t": [p(1, "body", 1), p(2, "title", 1), p(3, "notes", 1), p(4, "doc_title", 1)]},
        lengths,  # type: ignore[arg-type]
    )
    weighted = {unit.unit_id: unit.terms[0].weighted_tf for unit in result}

    # Same tf and length everywhere (norm = 1): wtf equals the field weight.
    assert weighted == {1: 1.0, 2: 2.5, 3: 0.7, 4: 1.5}
    assert [unit.unit_id for unit in result] == [2, 4, 1, 3]
    assert dict(DEFAULT_FIELD_WEIGHTS) == {
        "title": 2.5,
        "doc_title": 1.5,
        "body": 1.0,
        "notes": 0.7,
    }


def test_custom_weights_and_ignored_fields() -> None:
    ranker = BM25F(field_weights={"body": 1.0, "notes": 0.0})
    result = ranker.rank(
        stats(3, body=3.0, notes=3.0, title=3.0),
        {"t": [p(1, "notes", 5), p(2, "title", 5), p(3, "body", 1)]},
        {1: body(3), 2: body(3), 3: body(3)},
    )
    # Weight 0 and unlisted fields are ignored entirely, also for df (df = 1).
    assert [unit.unit_id for unit in result] == [3]
    assert result[0].terms[0].idf == pytest.approx(log(1 + 2.5 / 1.5), abs=TOLERANCE)


def test_bm25_is_body_only_including_document_frequency() -> None:
    # u1 has the term only in its title, u2 in its body (tf 1, len 4 = avg).
    # BM25: df = 1, N = 2: ln(1 + 1.5/1.5) = ln 2; wtf = 1 -> ln 2 / 2.2
    data = (
        stats(2, title=2.0, body=4.0),
        {"t": [p(1, "title", 1), p(2, "body", 1)]},
        {1: {"title": 2, "body": 4}, 2: {"title": 2, "body": 4}},
    )
    bm25 = BM25().rank(*data)  # type: ignore[arg-type]
    bm25f = BM25F().rank(*data)  # type: ignore[arg-type]

    assert [unit.unit_id for unit in bm25] == [2]
    assert bm25[0].score == pytest.approx(0.31506690025452055, abs=TOLERANCE)
    assert bm25f[0].terms[0].idf == pytest.approx(log(1 + 0.5 / 2.5), abs=TOLERANCE)  # df 2


# --- parameters ------------------------------------------------------------------------


def test_length_normalization_with_default_b() -> None:
    short_and_long = BM25().rank(
        stats(3, body=3.0), {"t": [p(1, "body", 2), p(2, "body", 2)]}, {1: body(3), 2: body(30)}
    )
    assert [unit.unit_id for unit in short_and_long] == [1, 2]
    assert short_and_long[0].score > short_and_long[1].score


def test_b_zero_disables_length_normalization() -> None:
    # norm = 1 regardless of length: both equal the SPEC apple score.
    result = BM25(b=0.0).rank(
        stats(3, body=3.0), {"t": [p(1, "body", 2)]}, {1: body(3)}
    ) + BM25(b=0.0).rank(stats(3, body=3.0), {"t": [p(2, "body", 2)]}, {2: body(30)})
    assert [unit.score for unit in result] == pytest.approx(
        [0.613018283132329, 0.613018283132329], abs=TOLERANCE
    )


def test_b_one_normalizes_fully() -> None:
    # norm = len/avg = 2, wtf = 1; idf = ln(8/3): ln(8/3) / 2.2
    result = BM25(b=1.0).rank(stats(3, body=3.0), {"t": [p(1, "body", 2)]}, {1: body(6)})
    assert result[0].terms[0].weighted_tf == pytest.approx(1.0, abs=TOLERANCE)
    assert result[0].score == pytest.approx(0.44583147864169376, abs=TOLERANCE)


def test_b_per_field() -> None:
    ranker = BM25F(b={"title": 0.0, "body": 1.0})
    result = ranker.rank(
        stats(3, title=1.0, body=1.0),
        {"t": [p(1, "title", 1), p(1, "body", 1)]},
        {1: {"title": 10, "body": 10}},
    )
    # title: 2.5 * 1 / 1 ; body: 1.0 * 1 / 10
    assert result[0].terms[0].weighted_tf == pytest.approx(2.6, abs=TOLERANCE)
    assert ranker.b["notes"] == 0.75  # unlisted fields keep the default


def test_k1_zero_makes_tf_binary() -> None:
    for tf in (1, 7, 1000):
        result = BM25(k1=0.0).rank(stats(3, body=3.0), {"t": [p(1, "body", tf)]}, {1: body(3)})
        assert result[0].score == pytest.approx(0.9808292530117263, abs=TOLERANCE)


def test_score_increases_with_tf_and_saturates_below_idf() -> None:
    previous = 0.0
    for tf in range(1, 60):
        result = BM25F().rank(stats(3, body=50.0), {"t": [p(1, "body", tf)]}, {1: body(50)})
        score = result[0].score
        assert score > previous
        assert score < result[0].terms[0].idf
        previous = score


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"k1": -0.1}, "k1"),
        ({"b": 1.5}, "b for"),
        ({"b": -0.1}, "b for"),
        ({"b": {"summary": 0.5}}, "unknown field"),
        ({"field_weights": {"summary": 1.0}}, "unknown field"),
        ({"field_weights": {"body": -1.0}}, "must be >= 0"),
    ],
)
def test_invalid_parameters_are_rejected(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        BM25F(**kwargs)  # type: ignore[arg-type]


# --- edge cases -----------------------------------------------------------------------


def test_empty_query_empty_corpus_and_absent_terms() -> None:
    assert BM25F().rank(SPEC_STATS, {}, {}) == []
    assert BM25F().rank(stats(0), {"anything": []}, {}) == []
    assert BM25F().rank(SPEC_STATS, {"absent": []}, SPEC_LENGTHS) == []
    # An absent term next to a present one changes nothing.
    with_absent = spec_rank(BM25(), "apple") == BM25().rank(
        SPEC_STATS, {"apple": SPEC_POSTINGS["apple"], "absent": []}, SPEC_LENGTHS
    )
    assert with_absent


def test_postings_with_no_positions_are_ignored() -> None:
    result = BM25().rank(SPEC_STATS, {"t": [Posting(1, "body", ())]}, SPEC_LENGTHS)
    assert result == []


def test_inconsistent_statistics_keep_idf_defined() -> None:
    # df > N cannot happen with a consistent index; N is raised to df.
    assert bm25_idf(1, 3) == pytest.approx(log(1 + 0.5 / 3.5), abs=TOLERANCE)
    assert bm25_idf(0, 1) == pytest.approx(log(1 + 0.5 / 1.5), abs=TOLERANCE)
    assert bm25_idf(1_000_000, 1) == pytest.approx(log(1 + 999_999.5 / 1.5), abs=TOLERANCE)


def test_missing_or_zero_lengths_are_rejected() -> None:
    with pytest.raises(ValueError, match="no field lengths given for unit 1"):
        BM25().rank(SPEC_STATS, {"t": [p(1, "body", 1)]}, {})
    with pytest.raises(ValueError, match="length is 0"):
        BM25().rank(SPEC_STATS, {"t": [p(1, "body", 1)]}, {1: body(0)})


def test_ties_are_broken_by_unit_id() -> None:
    # Identical tf and length: identical scores, whatever the input order.
    result = BM25().rank(
        stats(10, body=3.0),
        {"t": [p(9, "body", 1), p(4, "body", 1), p(7, "body", 1)]},
        {4: body(3), 7: body(3), 9: body(3)},
    )
    assert [unit.unit_id for unit in result] == [4, 7, 9]
    assert len({unit.score for unit in result}) == 1


def test_order_is_score_descending_and_deterministic() -> None:
    first = spec_rank(BM25F(), "apple", "banana", "cherry", "date")
    second = BM25F().rank(
        SPEC_STATS,
        {t: list(reversed(SPEC_POSTINGS[t])) for t in ("date", "cherry", "banana", "apple")},
        SPEC_LENGTHS,
    )
    assert [u.score for u in first] == sorted((u.score for u in first), reverse=True)
    assert [u.unit_id for u in first] == [u.unit_id for u in second]
    assert [u.score for u in first] == [u.score for u in second]


def test_contributions_always_sum_to_the_score() -> None:
    result = spec_rank(BM25F(), "apple", "banana", "cherry", "date")
    for unit in result:
        assert unit.score == fsum(term.score for term in unit.terms)
        assert abs(unit.score - sum(term.score for term in unit.terms)) < TOLERANCE


def test_numerical_stability_at_extremes() -> None:
    huge_tf = BM25F().rank(stats(3, body=3.0), {"t": [p(1, "body", 10_000_000)]}, {1: body(3)})
    huge_length = BM25F().rank(
        stats(3, body=1e-6), {"t": [p(1, "body", 1)]}, {1: body(10**9)}
    )
    huge_corpus = BM25F().rank(stats(10**12, body=3.0), {"t": [p(1, "body", 1)]}, {1: body(3)})

    for result in (huge_tf, huge_length, huge_corpus):
        assert len(result) == 1 and isfinite(result[0].score) and result[0].score > 0
    assert huge_tf[0].score < huge_tf[0].terms[0].idf
    assert huge_tf[0].score == pytest.approx(
        0.9808292530117263 * 1e7 / (1.2 + 1e7), abs=TOLERANCE
    )
    assert not math.isnan(huge_length[0].terms[0].weighted_tf)


# --- contract and boundaries -----------------------------------------------------------


def test_rankers_satisfy_the_frozen_protocol() -> None:
    rankers: list[Ranker] = [BM25F(), BM25()]
    assert all(isinstance(r.rank(SPEC_STATS, {}, {}), list) for r in rankers)


def test_ranking_package_runs_no_sql_and_reads_no_files() -> None:
    forbidden = {"sqlite3", "slidefind.index", "slidefind.parsing", "slidefind.analysis",
                 "os", "pathlib", "io", "open"}
    package_dir = Path(ranking_package.__file__).parent
    for source in sorted(package_dir.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            elif isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open":
                names = ["open"]
            for name in names:
                assert name not in forbidden and name.split(".")[0] not in {"sqlite3", "os"}, (
                    source.name,
                    name,
                )
