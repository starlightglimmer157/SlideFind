"""Query parsing (docs/SPEC.md, "Query processing and snippets").

Grammar:
    query   := part*
    part    := phrase | bare-text
    phrase  := QUOTE text QUOTE      (QUOTE is ", U+201C or U+201D)

- Bare terms are OR-combined and ranked.
- Every quoted phrase is required; several phrases are AND-combined.
- An unmatched quote is ordinary text: it and the words after it are bare.
- Text is tokenized by the analyzer only. This module never normalizes,
  stems or splits words itself.
"""

from collections.abc import Collection
from dataclasses import dataclass

from slidefind.analysis import STOPWORDS
from slidefind.models import Analyzer, Token

MAX_QUERY_LENGTH = 500
QUOTES = frozenset('"\u201c\u201d')


class SearchError(Exception):
    """Base class for search errors."""


class QueryTooLongError(SearchError, ValueError):
    """The query is longer than MAX_QUERY_LENGTH characters."""


@dataclass(frozen=True)
class QueryTerm:
    """A bare query term. ``exact`` is the exact-space term, ``stem`` the
    stem-space term; both come from the analyzer's Token."""

    exact: str
    stem: str
    text: str  # the query text the token came from, e.g. "Apples"


@dataclass(frozen=True)
class Phrase:
    """A quoted phrase and its analyzer tokens (positions start at 0).

    Compound tokens keep the analyzer's positions: in "tcp/ip stack" the
    compound tcp/ip and its first part tcp share position 0.
    """

    text: str
    tokens: tuple[Token, ...]

    @property
    def exact_terms(self) -> tuple[str, ...]:
        """Distinct exact-space terms, in phrase order."""
        return tuple(dict.fromkeys(token.exact for token in self.tokens))


@dataclass(frozen=True)
class ParsedQuery:
    text: str
    phrases: tuple[Phrase, ...]  # required, AND-combined
    bare_terms: tuple[QueryTerm, ...]  # OR-combined, distinct by stem
    dropped_stopwords: tuple[str, ...]  # bare stop words left out of the query
    # Stem-space terms passed to the ranker: bare terms plus every word of
    # every phrase, distinct, in order of first appearance in the query.
    scoring_terms: tuple[str, ...]
    # Stem-space terms to highlight as single words: scoring terms except the
    # stop words that occur only inside phrases (phrases are highlighted whole).
    highlight_terms: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        """True when nothing searchable is left: the result is empty, not an error."""
        return not self.phrases and not self.bare_terms


def split_quotes(text: str) -> list[tuple[bool, str]]:
    """Split ``text`` into (is_phrase, segment) parts, in order.

    Quotes pair up left to right. A final unmatched quote is dropped and the
    text after it is bare.
    """
    parts: list[tuple[bool, str]] = []
    segment_start = 0
    open_at: int | None = None
    for index, char in enumerate(text):
        if char not in QUOTES:
            continue
        if open_at is None:
            parts.append((False, text[segment_start:index]))
            open_at = index
        else:
            parts.append((True, text[open_at + 1 : index]))
            open_at = None
            segment_start = index + 1
    if open_at is None:
        parts.append((False, text[segment_start:]))
    else:
        parts.append((False, text[open_at + 1 :]))
    return [(is_phrase, segment) for is_phrase, segment in parts if segment]


def parse_query(
    text: str, analyzer: Analyzer, stopwords: Collection[str] = STOPWORDS
) -> ParsedQuery:
    """Parse and analyze a query. Raises QueryTooLongError over 500 characters.

    Stop words are dropped from bare terms unless nothing else remains in the
    query (SPEC). Phrases keep their stop words: they are indexed, so
    "to be or not to be" still matches.
    """
    if len(text) > MAX_QUERY_LENGTH:
        raise QueryTooLongError(
            f"query is {len(text)} characters long; the limit is {MAX_QUERY_LENGTH}"
        )

    phrases: list[Phrase] = []
    bare: list[QueryTerm] = []
    ordered_stems: list[tuple[str, bool, bool]] = []  # (stem, from_phrase, is_stopword)
    for is_phrase, segment in split_quotes(text):
        tokens = tuple(analyzer.analyze(segment))
        if is_phrase:
            if tokens:
                phrases.append(Phrase(segment.strip(), tokens))
            ordered_stems.extend((t.stem, True, t.exact in stopwords) for t in tokens)
        else:
            bare.extend(QueryTerm(t.exact, t.stem, segment[t.start : t.end]) for t in tokens)
            ordered_stems.extend((t.stem, False, t.exact in stopwords) for t in tokens)

    distinct: dict[str, QueryTerm] = {}
    for term in bare:
        distinct.setdefault(term.stem, term)
    content = [t for t in distinct.values() if t.exact not in stopwords]
    if content or phrases:
        kept = content
        dropped = tuple(t.exact for t in distinct.values() if t.exact in stopwords)
    else:
        kept = list(distinct.values())  # only stop words: keep them
        dropped = ()
    kept_stems = {t.stem for t in kept}

    scoring: dict[str, None] = {}
    highlight: dict[str, None] = {}
    for stem, from_phrase, is_stopword in ordered_stems:
        if from_phrase:
            scoring.setdefault(stem)
            if not is_stopword:
                highlight.setdefault(stem)
        elif stem in kept_stems:
            scoring.setdefault(stem)
            highlight.setdefault(stem)

    return ParsedQuery(
        text=text,
        phrases=tuple(phrases),
        bare_terms=tuple(kept),
        dropped_stopwords=dropped,
        scoring_terms=tuple(scoring),
        highlight_terms=tuple(highlight),
    )
