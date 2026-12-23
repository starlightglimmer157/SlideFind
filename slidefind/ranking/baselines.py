"""Baseline rankers for the evaluation (SPEC, "Evaluation and benchmarking").

- TermOverlap: number of distinct query terms present in the unit.
- TfIdfCosine: cosine similarity with document weight 1 + ln tf and query
  weight idf = ln(N / df).
"""

from collections.abc import Iterable, Mapping, Sequence
from math import log, sqrt
from typing import get_args

from slidefind.models import CorpusStats, FieldName, Posting, ScoredUnit, TermScore

from .common import finish, term_frequencies

ALL_FIELDS: tuple[FieldName, ...] = get_args(FieldName)


def _check_fields(fields: Iterable[FieldName]) -> tuple[FieldName, ...]:
    chosen = tuple(dict.fromkeys(fields))
    for field in chosen:
        if field not in ALL_FIELDS:
            raise ValueError(f"unknown field {field!r}")
    if not chosen:
        raise ValueError("at least one field is required")
    return chosen


class TermOverlap:
    """Score = number of distinct query terms found in the unit's fields.

    Each matching term contributes TermScore(term, idf=1.0,
    weighted_tf=<raw tf summed over fields>, score=1.0).
    """

    def __init__(self, fields: Iterable[FieldName] = ALL_FIELDS) -> None:
        self.fields = _check_fields(fields)

    def rank(
        self,
        stats: CorpusStats,
        postings: Mapping[str, Sequence[Posting]],
        lengths: Mapping[int, Mapping[FieldName, int]],
    ) -> list[ScoredUnit]:
        contributions: dict[int, list[TermScore]] = {}
        for term, by_unit in term_frequencies(postings, self.fields).items():
            for unit_id, tf_by_field in by_unit.items():
                contributions.setdefault(unit_id, []).append(
                    TermScore(
                        term=term,
                        idf=1.0,
                        weighted_tf=float(sum(tf_by_field.values())),
                        score=1.0,
                    )
                )
        return finish(contributions)


def unit_vector_norm(term_frequencies: Iterable[int]) -> float:
    """Euclidean norm of a unit's document vector: sqrt(sum (1 + ln tf)^2).

    Pass the tf of **every** term in the unit (summed over the same fields
    the TfIdfCosine ranker uses), not only the query terms. Zero tfs are ignored.
    """
    return sqrt(sum((1.0 + log(tf)) ** 2 for tf in term_frequencies if tf > 0))


class TfIdfCosine:
    """TF-IDF cosine similarity (lnc.ltc-style weighting).

    Document weight of term t in unit u: 1 + ln tf(t, u), with tf summed over
    ``fields``. Query weight of t: ln(N / df(t)). Query terms are distinct.

        score(u) = sum_t idf(t) * (1 + ln tf) / (|q| * |d_u|)

    |q| is the norm of the query's idf vector over terms with df > 0.
    |d_u| needs every term of the unit, which the Ranker inputs do not carry,
    so the norms are a constructor argument: unit_id -> unit_vector_norm(...)
    computed over the same fields. A term with df = N has idf 0 and adds 0.
    """

    def __init__(self, norms: Mapping[int, float], fields: Iterable[FieldName] = ALL_FIELDS):
        self.norms = norms
        self.fields = _check_fields(fields)

    def rank(
        self,
        stats: CorpusStats,
        postings: Mapping[str, Sequence[Posting]],
        lengths: Mapping[int, Mapping[FieldName, int]],
    ) -> list[ScoredUnit]:
        frequencies = term_frequencies(postings, self.fields)
        idfs = {
            term: log(max(stats.unit_count, len(by_unit)) / len(by_unit))
            for term, by_unit in frequencies.items()
        }
        query_norm = sqrt(sum(idf * idf for idf in idfs.values()))
        contributions: dict[int, list[TermScore]] = {}
        if query_norm == 0.0:
            # Every term occurs in every unit: all similarities are 0. Units
            # still match, so they are returned with score 0.
            query_norm = 1.0
        for term, by_unit in frequencies.items():
            idf = idfs[term]
            for unit_id, tf_by_field in by_unit.items():
                norm = self.norms.get(unit_id)
                if norm is None or norm <= 0.0:
                    raise ValueError(f"no positive vector norm given for unit {unit_id}")
                weight = 1.0 + log(sum(tf_by_field.values()))
                contributions.setdefault(unit_id, []).append(
                    TermScore(
                        term=term,
                        idf=idf,
                        weighted_tf=weight,
                        score=idf * weight / (query_norm * norm),
                    )
                )
        return finish(contributions)
