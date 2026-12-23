"""SearchService: query string to ranked, filtered, paginated page/slide results.

Flow: parse -> analyze -> candidate postings -> phrase filter -> rank -> filter
-> paginate -> snippets. Uses only the IndexReader protocol, the B3
Repository, the analyzer and a ranker. No SQL, no scoring formula here.
"""

import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from slidefind.index import DocumentRecord, IndexStore, Repository, UnitRecord
from slidefind.models import (
    Analyzer,
    IndexReader,
    Posting,
    Ranker,
    ScoredUnit,
    TermScore,
)
from slidefind.ranking import BM25F

from .phrase import matching_units
from .query import ParsedQuery, parse_query
from .snippet import Snippet, build_snippet

MAX_LIMIT = 50
DEFAULT_LIMIT = 10
FILE_TYPES = frozenset({"pdf", "pptx"})

# A ranked unit with its unit record, document record and linked paths.
_Match = tuple[ScoredUnit, UnitRecord, DocumentRecord, list[str]]


@dataclass(frozen=True)
class SearchResult:
    """One page or slide. Field names follow the API's result shape; unit_id
    and document_title are extra (the API model drops them)."""

    unit_id: int
    document_id: int
    document_name: str  # file name of the first linked path
    document_title: str
    paths: tuple[str, ...]  # every file with this content, sorted
    file_type: str
    unit_kind: str  # "page" or "slide"
    unit_number: int  # 1-based
    section: str  # the unit's title field, or ""
    score: float
    snippet: Snippet
    explanation: tuple[TermScore, ...]


@dataclass(frozen=True)
class SearchPage:
    total: int  # matching units after filters, before pagination
    took_ms: float
    results: tuple[SearchResult, ...]
    query: ParsedQuery
    limit: int
    offset: int


class SearchService:
    """Answers queries against one index.

    ``snapshot`` should return a context manager under which all reads see one
    committed state, such as ``IndexStore.snapshot``; ``from_store`` wires it.
    """

    def __init__(
        self,
        reader: IndexReader,
        repository: Repository,
        analyzer: Analyzer,
        ranker: Ranker,
        snapshot: Callable[[], AbstractContextManager[None]] = nullcontext,
    ) -> None:
        self.reader = reader
        self.repository = repository
        self.analyzer = analyzer
        self.ranker = ranker
        self.snapshot = snapshot

    @classmethod
    def from_store(
        cls, store: IndexStore, analyzer: Analyzer, ranker: Ranker | None = None
    ) -> "SearchService":
        return cls(store.reader, store.repository, analyzer, ranker or BM25F(), store.snapshot)

    def search(
        self,
        collection_id: int,
        query: str,
        *,
        file_type: str | None = None,
        name: str | None = None,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
    ) -> SearchPage:
        """Ranked results for ``query`` in one collection.

        ``file_type`` keeps only "pdf" or "pptx" results; ``name`` keeps
        results with a linked path containing it (case-insensitive). Filters
        apply after ranking against the whole collection, so they never change
        a score. Raises QueryTooLongError, ValueError for bad limit, offset or
        file_type, and NotFoundError for an unknown collection. A query with
        no usable tokens gives an empty page.
        """
        started = time.perf_counter()
        if not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_LIMIT}, got {limit}")
        if offset < 0:
            raise ValueError(f"offset must be >= 0, got {offset}")
        if file_type is not None and file_type not in FILE_TYPES:
            raise ValueError(f"file_type must be one of {sorted(FILE_TYPES)}, got {file_type!r}")
        parsed = parse_query(query, self.analyzer)

        with self.snapshot():
            self.repository.get_collection(collection_id)  # NotFoundError if unknown
            if parsed.is_empty:
                return _page(parsed, (), 0, started, limit, offset)
            ranked = self._rank(collection_id, parsed)
            if not ranked:
                return _page(parsed, (), 0, started, limit, offset)
            matches = self._filter(ranked, file_type, name)
            window = matches[offset : offset + limit]
            results = self._results(window, parsed)
        return _page(parsed, results, len(matches), started, limit, offset)

    # --- retrieval and ranking -----------------------------------------------------

    def _rank(self, collection_id: int, parsed: ParsedQuery) -> list[ScoredUnit]:
        """Score candidates. With phrases, candidates are the units matching
        every phrase; otherwise every unit containing any scoring term."""
        stem_postings: dict[str, list[Posting]] = {
            term: self.reader.postings(collection_id, term, "stem")
            for term in parsed.scoring_terms
        }
        candidates: set[int] | None = None
        for phrase in parsed.phrases:
            exact_postings = {
                term: self.reader.postings(collection_id, term, "exact")
                for term in phrase.exact_terms
            }
            matched = set(matching_units(phrase.tokens, exact_postings, "exact"))
            candidates = matched if candidates is None else candidates & matched
            if not candidates:
                return []

        unit_ids = sorted({p.unit_id for postings in stem_postings.values() for p in postings})
        if not unit_ids:
            return []
        stats = self.reader.stats(collection_id)
        lengths = self.reader.field_lengths(unit_ids)
        # The ranker sees every posting of every scoring term, so document
        # frequencies are those of the whole collection, whatever is kept.
        scored = self.ranker.rank(stats, stem_postings, lengths)
        if candidates is None:
            return scored
        kept = [unit for unit in scored if unit.unit_id in candidates]
        # Every phrase word is a scoring term, so a phrase match always has a
        # score; this guards against a ranker that leaves units out.
        missing = candidates - {unit.unit_id for unit in kept}
        kept.extend(ScoredUnit(unit_id, 0.0, ()) for unit_id in sorted(missing))
        return kept

    def _filter(
        self, ranked: Sequence[ScoredUnit], file_type: str | None, name: str | None
    ) -> list[_Match]:
        units = self.repository.get_units([unit.unit_id for unit in ranked])
        documents = self.repository.get_documents(sorted({u.document_id for u in units.values()}))
        paths = self.repository.document_paths(sorted(documents))
        needle = name.casefold() if name else None
        kept: list[_Match] = []
        for scored in ranked:
            unit = units.get(scored.unit_id)
            if unit is None:  # pragma: no cover - not possible inside one snapshot
                continue
            document = documents[unit.document_id]
            linked = paths.get(unit.document_id, [])
            if file_type is not None and document.file_type != file_type:
                continue
            if needle is not None and not any(needle in path.casefold() for path in linked):
                continue
            kept.append((scored, unit, document, linked))
        return kept

    def _results(
        self, window: Sequence[_Match], parsed: ParsedQuery
    ) -> tuple[SearchResult, ...]:
        texts = self.repository.unit_texts([scored.unit_id for scored, *_ in window])
        results = []
        for scored, unit, document, linked in window:
            fields = texts.get(scored.unit_id, {})
            name = PurePosixPath(linked[0]).name if linked else document.title
            results.append(
                SearchResult(
                    unit_id=scored.unit_id,
                    document_id=document.id,
                    document_name=name,
                    document_title=document.title,
                    paths=tuple(linked),
                    file_type=document.file_type,
                    unit_kind=unit.kind,
                    unit_number=unit.number,
                    section=fields.get("title", ""),
                    score=scored.score,
                    snippet=build_snippet(fields, self.analyzer, parsed),
                    explanation=scored.terms,
                )
            )
        return tuple(results)


def _page(
    parsed: ParsedQuery,
    results: tuple[SearchResult, ...],
    total: int,
    started: float,
    limit: int,
    offset: int,
) -> SearchPage:
    took_ms = (time.perf_counter() - started) * 1000.0
    return SearchPage(total, took_ms, results, parsed, limit, offset)


def to_api_dict(page: SearchPage) -> dict[str, Any]:
    """The page in exactly the API's SearchResponse shape (plain types)."""
    return {
        "total": page.total,
        "took_ms": page.took_ms,
        "results": [
            {
                "document_id": r.document_id,
                "document_name": r.document_name,
                "paths": list(r.paths),
                "file_type": r.file_type,
                "unit_kind": r.unit_kind,
                "unit_number": r.unit_number,
                "section": r.section,
                "score": r.score,
                "snippet": {
                    "text": r.snippet.text,
                    "highlights": [list(h) for h in r.snippet.highlights],
                },
                "explanation": [
                    {"term": t.term, "idf": t.idf, "weighted_tf": t.weighted_tf, "score": t.score}
                    for t in r.explanation
                ],
            }
            for r in page.results
        ],
    }
