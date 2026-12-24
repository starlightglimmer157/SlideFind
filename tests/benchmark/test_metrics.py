"""Hand-computed checks of the quality metrics (docs/SPEC.md, B9 "Tests")."""

import math

import pytest

from benchmarks.metrics import (
    Cutoffs,
    aggregate,
    dcg_at_k,
    first_relevant_rank,
    gain,
    macro_average,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
    score_query,
)

LOG2_3 = math.log2(3)


def test_a_worked_example() -> None:
    # ranks: 1 -> grade 2, 2 -> grade 0, 3 -> grade 1; three units judged relevant (2, 1, 1)
    ranking, judged = [2, 0, 1], [2, 1, 1]
    assert precision_at_k(ranking, 5) == 2 / 5
    assert precision_at_k(ranking, 3) == 2 / 3
    assert recall_at_k(ranking, judged, 10) == 2 / 3
    assert recall_at_k(ranking, judged, 1) == 1 / 3
    assert reciprocal_rank(ranking, judged) == 1.0
    dcg = 3 / 1 + 0 + 1 / 2  # (2^2-1)/log2(2) + 0 + (2^1-1)/log2(4)
    ideal = 3 / 1 + 1 / LOG2_3 + 1 / 2  # grades 2, 1, 1
    assert dcg_at_k(ranking, 10) == pytest.approx(dcg)
    assert ndcg_at_k(ranking, judged, 10) == pytest.approx(dcg / ideal)


def test_a_perfect_ranking() -> None:
    ranking = judged = [2, 2, 1]
    assert precision_at_k(ranking, 3) == 1.0
    assert recall_at_k(ranking, judged, 3) == 1.0
    assert reciprocal_rank(ranking, judged) == 1.0
    assert ndcg_at_k(ranking, judged, 10) == pytest.approx(1.0)


def test_a_completely_irrelevant_ranking() -> None:
    assert precision_at_k([0, 0, 0], 3) == 0.0
    assert recall_at_k([0, 0, 0], [2], 10) == 0.0
    assert reciprocal_rank([0, 0, 0], [2]) == 0.0
    assert ndcg_at_k([0, 0, 0], [2], 10) == 0.0
    assert first_relevant_rank([0, 0, 0]) is None


@pytest.mark.parametrize(
    ("ranking", "rank"), [([1], 1), ([0, 2], 2), ([0, 0, 1], 3), ([0] * 9 + [2], 10)]
)
def test_relevant_results_at_different_ranks(ranking: list[int], rank: int) -> None:
    assert first_relevant_rank(ranking) == rank
    assert reciprocal_rank(ranking, [ranking[rank - 1]]) == pytest.approx(1 / rank)
    assert ndcg_at_k(ranking, [ranking[rank - 1]], 10) == pytest.approx(1 / math.log2(rank + 1))


def test_an_empty_result_list() -> None:
    assert precision_at_k([], 5) == 0.0
    assert recall_at_k([], [2, 1], 10) == 0.0
    assert reciprocal_rank([], [1]) == 0.0
    assert dcg_at_k([], 10) == 0.0
    assert ndcg_at_k([], [1], 10) == 0.0


def test_fewer_results_than_k() -> None:
    # P@K still divides by K, so returning less is never rewarded.
    assert precision_at_k([1], 5) == 0.2
    assert precision_at_k([2, 1], 5) == 0.4
    assert recall_at_k([2], [2, 1], 10) == 0.5
    # nDCG compares with an ideal list that is also cut at K.
    assert ndcg_at_k([2], [2], 10) == 1.0
    assert ndcg_at_k([2, 1], [2, 1, 1], 2) == pytest.approx(1.0)


def test_a_query_without_relevant_units() -> None:
    assert precision_at_k([0, 0], 5) == 0.0
    assert recall_at_k([0, 0], [], 10) is None
    assert reciprocal_rank([0, 0], []) is None
    assert ndcg_at_k([0, 0], [], 10) is None
    assert recall_at_k([], [], 10) is None
    assert score_query([], [], Cutoffs()) == {
        "precision@5": 0.0,
        "recall@10": None,
        "reciprocal_rank": None,
        "ndcg@10": None,
    }


def test_graded_relevance() -> None:
    assert [gain(g) for g in (0, 1, 2)] == [0.0, 1.0, 3.0]
    judged = [2, 1]
    better, worse = ndcg_at_k([2, 1], judged, 10), ndcg_at_k([1, 2], judged, 10)
    assert better == pytest.approx(1.0)
    assert worse == pytest.approx((1 + 3 / LOG2_3) / (3 + 1 / LOG2_3))
    assert better is not None and worse is not None and better > worse
    # Binary metrics ignore the grade.
    assert precision_at_k([1, 1], 2) == precision_at_k([2, 2], 2) == 1.0


def test_the_cutoff_applies_to_every_metric() -> None:
    cutoffs = Cutoffs(precision=2, recall=3, ndcg=3)
    assert cutoffs.depth == 3
    # The only relevant unit is at rank 4, beyond the depth: RR is 0, not 1/4.
    scores = score_query([0, 0, 0, 2], [2], cutoffs)
    assert scores == {"precision@2": 0.0, "recall@3": 0.0, "reciprocal_rank": 0.0, "ndcg@3": 0.0}
    assert score_query([0, 2], [2], cutoffs)["reciprocal_rank"] == 0.5


@pytest.mark.parametrize("k", [0, -1, 1.5, True, "5"])
def test_invalid_k(k: object) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        precision_at_k([1], k)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="positive integer"):
        ndcg_at_k([1], [1], k)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="positive integer"):
        Cutoffs(precision=k)  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [3, -1, True, 1.0, None])
def test_invalid_grades(bad: object) -> None:
    with pytest.raises(ValueError, match="grades 0, 1 or 2"):
        precision_at_k([1, bad], 2)  # type: ignore[list-item]
    with pytest.raises(ValueError, match="grades 0, 1 or 2"):
        reciprocal_rank([1], [bad])  # type: ignore[list-item]


def test_judged_lists_only_relevant_units_and_cannot_be_exceeded() -> None:
    with pytest.raises(ValueError, match="relevant units only"):
        recall_at_k([1], [1, 0], 10)
    # Two relevant results but one relevant unit: duplicates or bad judgments.
    with pytest.raises(ValueError, match="only 1 judged"):
        recall_at_k([1, 1], [1], 10)


def test_macro_average_and_aggregate() -> None:
    assert macro_average([1.0, 0.0, 0.5]) == 0.5
    assert macro_average([]) is None
    with pytest.raises(ValueError, match="undefined value"):
        macro_average([1.0, None])
    per_query = {
        "a": {"precision@5": 0.4, "ndcg@10": 1.0},
        "b": {"precision@5": 0.0, "ndcg@10": 0.5},
    }
    assert aggregate(per_query) == {"precision@5": 0.2, "ndcg@10": 0.75}
    assert aggregate({}) == {}
