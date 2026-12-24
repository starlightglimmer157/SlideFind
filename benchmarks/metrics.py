"""Search-quality metrics. Pure functions over grades; no SlideFind imports.

A ranking is the list of grades of the returned units, best first:
``ranking[0]`` is the grade of rank 1. A grade is 0 (not relevant, including
unjudged results), 1 (partly relevant) or 2 (highly relevant). "Relevant"
means grade > 0, as in docs/SPEC.md ("Evaluation and benchmarking").
``judged`` is the grades of every unit judged relevant for the query (grade
> 0), in any order; it is what recall and the ideal DCG are computed from.

Definitions, with rel_i the grade at rank i and R the number of relevant units:

    P@K    = |{i <= K : rel_i > 0}| / K
    R@K    = |{i <= K : rel_i > 0}| / R                  undefined when R = 0
    RR     = 1 / (rank of the first result with rel_i > 0), 0 if none is returned
    DCG@K  = sum_{i=1..min(K, n)} (2^rel_i - 1) / log2(i + 1)
    nDCG@K = DCG@K / IDCG@K                              undefined when R = 0

IDCG@K is the DCG@K of the ideal ranking: the judged grades sorted from high to
low. P@K divides by K even when fewer than K results come back, so returning
fewer results is never rewarded. Undefined values are ``None``, never NaN.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

GRADES = (0, 1, 2)


def _check_k(k: int) -> None:
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError(f"K must be a positive integer, got {k!r}")


def _check_grades(grades: Iterable[int], what: str) -> list[int]:
    checked = list(grades)
    for grade in checked:
        if isinstance(grade, bool) or not isinstance(grade, int) or grade not in GRADES:
            raise ValueError(f"{what} must contain grades 0, 1 or 2, got {grade!r}")
    return checked


def _check_judged(judged: Iterable[int]) -> list[int]:
    grades = _check_grades(judged, "judged grades")
    if 0 in grades:
        raise ValueError("judged grades lists relevant units only (grade 1 or 2)")
    return grades


def precision_at_k(ranking: Sequence[int], k: int) -> float:
    """Fraction of the first K positions that hold a relevant result."""
    _check_k(k)
    grades = _check_grades(ranking, "ranking")
    return sum(1 for grade in grades[:k] if grade > 0) / k


def recall_at_k(ranking: Sequence[int], judged: Sequence[int], k: int) -> float | None:
    """Fraction of the relevant units found in the first K results.

    ``None`` when the query has no relevant units. Raises ValueError if the
    ranking holds more relevant results than were judged relevant.
    """
    _check_k(k)
    grades = _check_grades(ranking, "ranking")
    relevant = _check_judged(judged)
    found = sum(1 for grade in grades[:k] if grade > 0)
    if found > len(relevant):
        raise ValueError(f"{found} relevant results returned but only {len(relevant)} judged")
    return found / len(relevant) if relevant else None


def first_relevant_rank(ranking: Sequence[int]) -> int | None:
    """1-based rank of the first relevant result, or None."""
    for rank, grade in enumerate(_check_grades(ranking, "ranking"), start=1):
        if grade > 0:
            return rank
    return None


def reciprocal_rank(ranking: Sequence[int], judged: Sequence[int]) -> float | None:
    """1 / rank of the first relevant result; 0 if none is returned; None if
    the query has no relevant units."""
    if not _check_judged(judged):
        _check_grades(ranking, "ranking")
        return None
    rank = first_relevant_rank(ranking)
    return 0.0 if rank is None else 1.0 / rank


def gain(grade: int) -> float:
    """Exponential gain 2^grade - 1: 0, 1 and 3 for grades 0, 1 and 2."""
    return float(2**grade - 1)


def dcg_at_k(ranking: Sequence[int], k: int) -> float:
    """Discounted cumulative gain of the first K results (log2(i + 1) discount)."""
    _check_k(k)
    grades = _check_grades(ranking, "ranking")
    return sum(gain(grade) / math.log2(rank + 1) for rank, grade in enumerate(grades[:k], 1))


def ndcg_at_k(ranking: Sequence[int], judged: Sequence[int], k: int) -> float | None:
    """DCG@K divided by the DCG@K of the ideal ranking. None without relevant units."""
    _check_k(k)
    ideal = sorted(_check_judged(judged), reverse=True)
    ideal_dcg = dcg_at_k(ideal, k)
    if ideal_dcg == 0.0:
        _check_grades(ranking, "ranking")
        return None
    return dcg_at_k(ranking, k) / ideal_dcg


@dataclass(frozen=True)
class Cutoffs:
    """The K of each metric. SPEC defaults: P@5, R@10, nDCG@10, RR within 10."""

    precision: int = 5
    recall: int = 10
    ndcg: int = 10

    def __post_init__(self) -> None:
        for k in (self.precision, self.recall, self.ndcg):
            _check_k(k)

    @property
    def depth(self) -> int:
        """How many results a ranking needs for every metric."""
        return max(self.precision, self.recall, self.ndcg)

    def names(self) -> tuple[str, str, str, str]:
        return (
            f"precision@{self.precision}",
            f"recall@{self.recall}",
            "reciprocal_rank",
            f"ndcg@{self.ndcg}",
        )


def score_query(
    ranking: Sequence[int], judged: Sequence[int], cutoffs: Cutoffs
) -> dict[str, float | None]:
    """All four metrics of one query, keyed by ``cutoffs.names()``.

    The ranking is cut to ``cutoffs.depth`` first, so RR only looks as deep as
    the other metrics. Without relevant units only P@K is defined.
    """
    top = list(ranking)[: cutoffs.depth]
    p_name, r_name, rr_name, n_name = cutoffs.names()
    return {
        p_name: precision_at_k(top, cutoffs.precision),
        r_name: recall_at_k(top, judged, cutoffs.recall),
        rr_name: reciprocal_rank(top, judged),
        n_name: ndcg_at_k(top, judged, cutoffs.ndcg),
    }


def macro_average(values: Iterable[float | None]) -> float | None:
    """Arithmetic mean over queries, each query weighing the same.

    Raises ValueError on ``None`` so undefined values are never dropped
    silently; callers decide which queries take part.
    """
    collected = list(values)
    if any(value is None for value in collected):
        raise ValueError("macro_average got an undefined value; filter queries explicitly")
    numbers = [value for value in collected if value is not None]
    return sum(numbers) / len(numbers) if numbers else None


def aggregate(per_query: Mapping[str, Mapping[str, float | None]]) -> dict[str, float | None]:
    """Macro averages of each metric over the given queries (all answerable)."""
    names: list[str] = []
    for metrics in per_query.values():
        for name in metrics:
            if name not in names:
                names.append(name)
    return {name: macro_average(m[name] for m in per_query.values()) for name in names}
