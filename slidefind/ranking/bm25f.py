"""BM25F and BM25 (docs/SPEC.md, "Ranking").

For query term t and unit u, with field f:

    idf(t)  = ln(1 + (N - df + 0.5) / (df + 0.5))
    wtf     = sum over f of  w_f * tf_f / (1 - b_f + b_f * len_f / avglen_f)
    score   = sum over t of  idf(t) * wtf / (k1 + wtf)

BM25 is the body-only configuration (weight 1.0) of BM25F. It omits the
constant (k1 + 1) factor of textbook BM25, which does not change the order.
"""

from collections.abc import Mapping, Sequence
from math import log
from typing import get_args

from slidefind.models import CorpusStats, FieldName, Posting, ScoredUnit, TermScore

from .common import finish, term_frequencies

DEFAULT_K1 = 1.2
DEFAULT_B = 0.75
DEFAULT_FIELD_WEIGHTS: Mapping[FieldName, float] = {
    "title": 2.5,
    "doc_title": 1.5,
    "body": 1.0,
    "notes": 0.7,
}
ALL_FIELDS: tuple[FieldName, ...] = get_args(FieldName)


def bm25_idf(unit_count: int, df: int) -> float:
    """ln(1 + (N - df + 0.5) / (df + 0.5)). Always > 0 for df <= N.

    N is raised to df if the statistics are inconsistent (df > N), so the
    logarithm is always defined.
    """
    n = max(unit_count, df)
    return log(1.0 + (n - df + 0.5) / (df + 0.5))


class BM25F:
    """Field-weighted BM25. Implements the Ranker protocol.

    k1 >= 0 controls tf saturation. b in [0, 1] controls length
    normalization, either one value for every field or a value per field
    (fields not listed use DEFAULT_B). field_weights selects the fields that
    are scored; a field with weight 0 or not listed is ignored completely,
    including for document frequency.
    """

    def __init__(
        self,
        k1: float = DEFAULT_K1,
        b: float | Mapping[FieldName, float] = DEFAULT_B,
        field_weights: Mapping[FieldName, float] = DEFAULT_FIELD_WEIGHTS,
    ) -> None:
        if k1 < 0:
            raise ValueError(f"k1 must be >= 0, got {k1}")
        for field, weight in field_weights.items():
            if field not in ALL_FIELDS:
                raise ValueError(f"unknown field {field!r} in field_weights")
            if weight < 0:
                raise ValueError(f"field weight for {field!r} must be >= 0, got {weight}")
        b_by_field = dict.fromkeys(ALL_FIELDS, DEFAULT_B)
        if isinstance(b, Mapping):
            for field, value in b.items():
                if field not in ALL_FIELDS:
                    raise ValueError(f"unknown field {field!r} in b")
                b_by_field[field] = value
        else:
            b_by_field = dict.fromkeys(ALL_FIELDS, b)
        for field, value in b_by_field.items():
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"b for {field!r} must be in [0, 1], got {value}")

        self.k1 = float(k1)
        self.b: Mapping[FieldName, float] = b_by_field
        self.field_weights: Mapping[FieldName, float] = {
            field: float(weight) for field, weight in field_weights.items() if weight > 0
        }

    def rank(
        self,
        stats: CorpusStats,
        postings: Mapping[str, Sequence[Posting]],
        lengths: Mapping[int, Mapping[FieldName, int]],
    ) -> list[ScoredUnit]:
        """Score every unit that contains at least one query term.

        Each key of ``postings`` is one distinct query term, so a repeated
        query term cannot count twice. Fields whose average length is 0 are
        skipped. A unit counts once in df however many fields match.
        ``lengths`` must contain every unit that appears in a scored field.
        Results are ordered by score descending, then unit_id ascending.
        """
        fields = [
            field
            for field in self.field_weights
            if stats.avg_field_len.get(field, 0.0) > 0.0
        ]
        frequencies = term_frequencies(postings, fields)
        contributions: dict[int, list[TermScore]] = {}
        for term, by_unit in frequencies.items():
            idf = bm25_idf(stats.unit_count, len(by_unit))
            for unit_id, tf_by_field in by_unit.items():
                weighted_tf = self._weighted_tf(unit_id, tf_by_field, stats, lengths)
                score = idf * weighted_tf / (self.k1 + weighted_tf)
                contributions.setdefault(unit_id, []).append(
                    TermScore(term=term, idf=idf, weighted_tf=weighted_tf, score=score)
                )
        return finish(contributions)

    def _weighted_tf(
        self,
        unit_id: int,
        tf_by_field: Mapping[FieldName, int],
        stats: CorpusStats,
        lengths: Mapping[int, Mapping[FieldName, int]],
    ) -> float:
        unit_lengths = lengths.get(unit_id)
        if unit_lengths is None:
            raise ValueError(f"no field lengths given for unit {unit_id}")
        total = 0.0
        for field, tf in tf_by_field.items():
            length = unit_lengths.get(field, 0)
            if length < 1:
                raise ValueError(
                    f"unit {unit_id} has the term {tf} time(s) in {field!r} "
                    f"but its length is {length}"
                )
            b = self.b[field]
            normalization = 1.0 - b + b * length / stats.avg_field_len[field]
            total += self.field_weights[field] * tf / normalization
        return total


class BM25(BM25F):
    """BM25: BM25F over the body field only, weight 1.0."""

    def __init__(self, k1: float = DEFAULT_K1, b: float = DEFAULT_B) -> None:
        super().__init__(k1=k1, b=b, field_weights={"body": 1.0})
