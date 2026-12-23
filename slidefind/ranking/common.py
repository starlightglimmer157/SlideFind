"""Shared helpers for the rankers. Pure functions: no SQL, no files."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from math import fsum

from slidefind.models import (
    FieldName,
    IndexReader,
    Posting,
    Ranker,
    ScoredUnit,
    Space,
    TermScore,
)

# term -> unit_id -> field -> term frequency
TermFrequencies = dict[str, dict[int, dict[FieldName, int]]]


def term_frequencies(
    postings: Mapping[str, Sequence[Posting]], fields: Collection[FieldName]
) -> TermFrequencies:
    """Group postings by term and unit, keeping only the given fields.

    tf is len(positions). Terms whose postings fall entirely outside the
    fields are dropped, so a term only counts where the ranker scores.
    """
    grouped: TermFrequencies = {}
    for term, term_postings in postings.items():
        by_unit: dict[int, dict[FieldName, int]] = {}
        for posting in term_postings:
            tf = len(posting.positions)
            if posting.field not in fields or tf == 0:
                continue
            per_field = by_unit.setdefault(posting.unit_id, {})
            per_field[posting.field] = per_field.get(posting.field, 0) + tf
        if by_unit:
            grouped[term] = by_unit
    return grouped


def finish(contributions: Mapping[int, list[TermScore]]) -> list[ScoredUnit]:
    """Sum each unit's contributions and order by score descending, then unit id.

    The score is math.fsum of the contributions, so it does not depend on the
    order terms were added and equals their exact sum, correctly rounded.
    """
    scored = [
        ScoredUnit(unit_id=unit_id, score=fsum(t.score for t in terms), terms=tuple(terms))
        for unit_id, terms in contributions.items()
    ]
    scored.sort(key=lambda unit: (-unit.score, unit.unit_id))
    return scored


def rank_terms(
    reader: IndexReader,
    ranker: Ranker,
    collection_id: int,
    terms: Iterable[str],
    space: Space,
) -> list[ScoredUnit]:
    """Load what ``ranker`` needs from ``reader`` and rank one bag of terms.

    Repeated and empty terms are dropped (a repeated query term counts once),
    keeping first-seen order for the explanation. This is a convenience for
    callers that rank bare terms directly; the search service (B6) may load
    postings itself, for example to apply phrase filters first.
    """
    unique = [term for term in dict.fromkeys(terms) if term]
    if not unique:
        return []
    stats = reader.stats(collection_id)
    postings = {term: reader.postings(collection_id, term, space) for term in unique}
    unit_ids = sorted({p.unit_id for term_postings in postings.values() for p in term_postings})
    lengths = reader.field_lengths(unit_ids) if unit_ids else {}
    return ranker.rank(stats, postings, lengths)
