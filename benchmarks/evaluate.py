"""Running the benchmark queries through SlideFind's search and scoring them.

A result is matched to the judgments by its stable unit key
``<path>#<unit_number>``. Identical files share one document (B5); a result
then lists every linked path, and the best grade among them counts.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from slidefind.index import IndexStore
from slidefind.models import Analyzer
from slidefind.search import SearchResult, SearchService

from . import metrics
from .dataset import Dataset, Query, unit_key
from .methods import ranker_factory, search_service


@dataclass(frozen=True)
class Retrieved:
    rank: int
    key: str  # unit key of the first linked path
    grade: int  # 0 when not relevant or not judged
    judged: bool  # an explicit judgment row exists
    score: float


@dataclass
class QueryOutcome:
    query: Query
    method: str
    results: list[Retrieved] = field(default_factory=list)  # the top `depth` results
    total: int = 0  # matching units reported by the search
    metrics: dict[str, float | None] = field(default_factory=dict)
    first_relevant_rank: int | None = None
    unjudged: int = 0  # retrieved units without a judgment row (counted as not relevant)
    ties: int = 0  # adjacent results in the top `depth` with equal scores
    tie_at_cutoff: bool = False  # result `depth` and `depth + 1` have equal scores
    distractors: list[str] = field(default_factory=list)  # judged-0 units in the top P@K
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query.query_id,
            "split": self.query.split,
            "text": self.query.text,
            "type": self.query.file_type,
            "features": list(self.query.features),
            "answerable": self.query.answerable,
            "total": self.total,
            "metrics": self.metrics,
            "first_relevant_rank": self.first_relevant_rank,
            "unjudged_retrieved": self.unjudged,
            "ties": self.ties,
            "tie_at_cutoff": self.tie_at_cutoff,
            "distractors_in_top_k": self.distractors,
            "error": self.error,
            "results": [
                {
                    "rank": r.rank,
                    "unit": r.key,
                    "grade": r.grade,
                    "judged": r.judged,
                    "score": r.score,
                }
                for r in self.results
            ],
        }


def grade_of(result: SearchResult, judgments: dict[str, int]) -> tuple[int, bool]:
    """(grade, judged) for a result, over all of its linked paths."""
    grades = [
        judgments[k]
        for k in (unit_key(p, result.unit_number) for p in result.paths)
        if k in judgments
    ]
    return (max(grades), True) if grades else (0, False)


def score_outcome(outcome: QueryOutcome, dataset: Dataset) -> None:
    ranking = [r.grade for r in outcome.results]
    judged = dataset.relevant_grades(outcome.query.query_id)
    outcome.metrics = metrics.score_query(ranking, judged, dataset.cutoffs)
    outcome.first_relevant_rank = metrics.first_relevant_rank(ranking)


def run_query(
    collection_id: int,
    query: Query,
    dataset: Dataset,
    method: str,
    service: SearchService,
) -> QueryOutcome:
    outcome = QueryOutcome(query, method)
    depth = dataset.cutoffs.depth
    judgments = dict(dataset.grades(query.query_id))
    try:
        page = service.search(collection_id, query.text, file_type=query.file_type, limit=depth + 1)
    except Exception as exc:  # a failed query scores 0 and stays in the averages
        outcome.error = f"{type(exc).__name__}: {exc}"
        score_outcome(outcome, dataset)
        return outcome
    outcome.total = page.total
    ranked: Sequence[SearchResult] = page.results
    for rank, result in enumerate(ranked[:depth], start=1):
        grade, judged = grade_of(result, judgments)
        key = (
            unit_key(result.paths[0], result.unit_number)
            if result.paths
            else f"?#{result.unit_number}"
        )
        outcome.results.append(Retrieved(rank, key, grade, judged, result.score))
        outcome.unjudged += 0 if judged else 1
    scores = [r.score for r in ranked]
    top = scores[:depth]
    outcome.ties = sum(1 for a, b in zip(top, top[1:], strict=False) if a == b)
    outcome.tie_at_cutoff = len(scores) > depth and scores[depth - 1] == scores[depth]
    outcome.distractors = [
        r.key for r in outcome.results[: dataset.cutoffs.precision] if r.judged and r.grade == 0
    ]
    score_outcome(outcome, dataset)
    return outcome


def evaluate(
    store: IndexStore,
    collection_id: int,
    dataset: Dataset,
    analyzer: Analyzer,
    methods: Sequence[str],
) -> dict[str, list[QueryOutcome]]:
    """Every query with every method, in dataset order."""
    results: dict[str, list[QueryOutcome]] = {}
    for method in methods:
        make_ranker = ranker_factory(method, store, collection_id, analyzer)
        service = search_service(store, analyzer, make_ranker())
        results[method] = [
            run_query(collection_id, query, dataset, method, service) for query in dataset.queries
        ]
    return results


def _group(outcomes: Sequence[QueryOutcome]) -> dict[str, Any]:
    """Macro averages over answerable queries; errors stay in with their zeros."""
    answerable = [o for o in outcomes if o.query.answerable]
    per_query = {o.query.query_id: o.metrics for o in answerable}
    return {
        "queries": len(answerable),
        "failed": sum(1 for o in answerable if o.error),
        "metrics": metrics.aggregate(per_query) if per_query else {},
    }


def summarize(outcomes: Sequence[QueryOutcome], dataset: Dataset) -> dict[str, Any]:
    features = sorted({f for o in outcomes for f in o.query.features})
    no_answer = [o for o in outcomes if not o.query.answerable]
    return {
        "overall": _group(outcomes),
        "by_split": {
            s: _group([o for o in outcomes if o.query.split == s]) for s in ("dev", "test")
        },
        "by_feature": {
            f: _group([o for o in outcomes if f in o.query.features])
            for f in features
            if any(f in o.query.features and o.query.answerable for o in outcomes)
        },
        "no_answer": {
            "queries": len(no_answer),
            "returned_nothing": sum(1 for o in no_answer if o.total == 0 and not o.error),
            "returned_results": [
                {"query_id": o.query.query_id, "total": o.total} for o in no_answer if o.total
            ],
            "failed": sum(1 for o in no_answer if o.error),
        },
        "unjudged_retrieved": sum(o.unjudged for o in outcomes),
        "queries_with_ties_at_cutoff": [o.query.query_id for o in outcomes if o.tie_at_cutoff],
        "judgment_mode": dataset.judgment_mode,
    }
