"""The ranking methods compared by the benchmark, as B4 provides them.

Each method is a B4 ranker passed to B6's ``SearchService``; query parsing,
phrase filtering, the analyzer and snippets are identical for all of them
(see docs/handoffs/B6.md, "For B9"). ``bm25f`` is what SlideFind ships.
"""

from collections import Counter
from collections.abc import Callable

from slidefind.index import IndexStore
from slidefind.models import Analyzer, FieldName, Ranker
from slidefind.ranking import BM25, BM25F, TermOverlap, TfIdfCosine, unit_vector_norm
from slidefind.search import SearchService

from .dataset import METHODS

LABELS = {
    "bm25f": "BM25F (production)",
    "bm25": "BM25 (body only)",
    "tfidf": "TF-IDF cosine",
    "overlap": "Term overlap",
}
TFIDF_FIELDS: tuple[FieldName, ...] = ("doc_title", "title", "body", "notes")  # its defaults


def collection_unit_ids(store: IndexStore, collection_id: int) -> list[int]:
    """Every unit of the collection, through the B3 repository (no SQL here)."""
    repository = store.repository
    document_ids = sorted(
        {f.document_id for f in repository.list_files(collection_id) if f.document_id is not None}
    )
    unit_ids: list[int] = []
    for document_id in document_ids:
        for number in range(1, repository.count_units(document_id) + 1):
            unit = repository.find_unit(document_id, number)
            if unit is not None:
                unit_ids.append(unit.id)
    return unit_ids


def tfidf_norms(store: IndexStore, collection_id: int, analyzer: Analyzer) -> dict[int, float]:
    """unit_id -> |d_u| for TfIdfCosine.

    The norm needs the frequency of every stem-space term in the unit, which the
    Ranker inputs do not carry (B4). It is computed by analysing the stored unit
    text with the same analyzer the index was built with: the stems and their
    counts are exactly the stem-space postings of those fields.
    """
    unit_ids = collection_unit_ids(store, collection_id)
    texts = store.repository.unit_texts(unit_ids)
    norms: dict[int, float] = {}
    for unit_id in unit_ids:
        counts: Counter[str] = Counter()
        for field in TFIDF_FIELDS:
            counts.update(
                token.stem for token in analyzer.analyze(texts.get(unit_id, {}).get(field, ""))
            )
        norms[unit_id] = unit_vector_norm(counts.values())
    return norms


def ranker_factory(
    method: str, store: IndexStore, collection_id: int, analyzer: Analyzer
) -> Callable[[], Ranker]:
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}; choose from {METHODS}")
    if method == "bm25f":
        return BM25F
    if method == "bm25":
        return BM25
    if method == "overlap":
        return TermOverlap
    norms = tfidf_norms(store, collection_id, analyzer)
    return lambda: TfIdfCosine(norms)


def search_service(store: IndexStore, analyzer: Analyzer, ranker: Ranker) -> SearchService:
    return SearchService(store.reader, store.repository, analyzer, ranker, store.snapshot)
