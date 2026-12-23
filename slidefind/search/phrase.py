"""Phrase matching over positions (SPEC: "A phrase matches when exact-space
positions are consecutive within one field").

A phrase is a list of (term, offset) pairs, where offset is the token's
position relative to the phrase's first position. It occurs at start p in a
field when every term has a position p + offset there: the positions of each
term, shifted back by its offset, are intersected.
"""

from collections.abc import Collection, Mapping, Sequence

from slidefind.models import FieldName, Posting, Space, Token


def term_offsets(tokens: Sequence[Token], space: Space = "exact") -> list[tuple[str, int]]:
    """(term, offset) for each token, using ``token.exact`` or ``token.stem``.

    Compound tokens share a position with their first part, so two pairs can
    have the same offset; both are then required at that position.
    """
    if not tokens:
        return []
    base = min(token.position for token in tokens)
    seen: dict[tuple[str, int], None] = {}
    for token in tokens:
        term = token.exact if space == "exact" else token.stem
        seen.setdefault((term, token.position - base))
    return list(seen)


def phrase_starts(
    offsets: Sequence[tuple[str, int]], positions: Mapping[str, Collection[int]]
) -> set[int]:
    """Start positions where every (term, offset) is present.

    Repeated words work naturally: "the the" is [("the", 0), ("the", 1)].
    """
    if not offsets:
        return set()
    # Start from the rarest term to keep the intersection small.
    ordered = sorted(offsets, key=lambda pair: len(positions.get(pair[0], ())))
    term, offset = ordered[0]
    starts = {p - offset for p in positions.get(term, ())}
    for term, offset in ordered[1:]:
        if not starts:
            break
        present = positions.get(term, ())
        starts = {s for s in starts if s + offset in present}
    return starts


def matching_units(
    tokens: Sequence[Token],
    postings: Mapping[str, Sequence[Posting]],
    space: Space = "exact",
) -> dict[int, frozenset[FieldName]]:
    """Units where the phrase occurs, with the fields it occurs in.

    ``postings`` maps each term of the phrase (in ``space``) to its postings.
    All terms must be in the same unit and the same field, consecutively and
    in order. Occurrences never span two fields.
    """
    offsets = term_offsets(tokens, space)
    if not offsets:
        return {}
    by_term: dict[str, dict[tuple[int, FieldName], set[int]]] = {}
    for term in {term for term, _ in offsets}:
        located: dict[tuple[int, FieldName], set[int]] = {}
        for posting in postings.get(term, ()):
            located.setdefault((posting.unit_id, posting.field), set()).update(posting.positions)
        by_term[term] = located

    rarest = min(by_term, key=lambda term: len(by_term[term]))
    matches: dict[int, set[FieldName]] = {}
    for key in sorted(by_term[rarest]):
        if not all(key in located for located in by_term.values()):
            continue
        positions = {term: located[key] for term, located in by_term.items()}
        if phrase_starts(offsets, positions):
            unit_id, field = key
            matches.setdefault(unit_id, set()).add(field)
    return {unit_id: frozenset(fields) for unit_id, fields in matches.items()}
