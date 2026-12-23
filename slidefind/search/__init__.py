"""Search: query parsing, phrase matching, ranking orchestration and snippets.

Uses the analyzer, the IndexReader protocol, the B3 Repository and a ranker.
Runs no SQL and implements no scoring formula.
"""

from .phrase import matching_units, phrase_starts, term_offsets
from .query import (
    MAX_QUERY_LENGTH,
    ParsedQuery,
    Phrase,
    QueryTerm,
    QueryTooLongError,
    SearchError,
    parse_query,
    split_quotes,
)
from .service import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SearchPage,
    SearchResult,
    SearchService,
    to_api_dict,
)
from .snippet import SNIPPET_WIDTH, Hit, Snippet, build_snippet, find_hits, make_snippet

__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "MAX_QUERY_LENGTH",
    "SNIPPET_WIDTH",
    "Hit",
    "ParsedQuery",
    "Phrase",
    "QueryTerm",
    "QueryTooLongError",
    "SearchError",
    "SearchPage",
    "SearchResult",
    "SearchService",
    "Snippet",
    "build_snippet",
    "find_hits",
    "make_snippet",
    "matching_units",
    "parse_query",
    "phrase_starts",
    "split_quotes",
    "term_offsets",
    "to_api_dict",
]
