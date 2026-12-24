"""Pooling: export unlabelled candidates for a person to judge.

For a corpus without judgments (your own lecture folder, say), index it in a
temporary database, run every query with every method and write the union of
each method's top results as a CSV in the qrels format with an empty grade
(docs/SPEC.md: "Judge the pooled top 10 of all methods"). No grade is
suggested; the CSV is for human labelling.
"""

import csv
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore
from slidefind.indexing import Indexer, resolve_root
from slidefind.parsing import default_registry

from .dataset import METHODS, Query
from .methods import ranker_factory, search_service

HEADER = (
    "query_id",
    "file",
    "unit_number",
    "grade",
    "found_by",
    "best_rank",
    "query_text",
    "snippet",
)


@dataclass
class Candidate:
    query: Query
    file: str
    unit_number: int
    best_rank: int
    snippet: str
    found_by: list[str] = field(default_factory=list)


def pool(corpus_root: Path, queries: list[Query], out_csv: Path, depth: int = 10) -> int:
    """Write the pooled candidates; return how many rows were written."""
    if not 1 <= depth <= 50:
        raise ValueError("depth must be between 1 and 50")
    analyzer = TextAnalyzer()
    candidates: dict[tuple[str, str, int], Candidate] = {}
    with tempfile.TemporaryDirectory(prefix="slidefind-pool-") as tmp:
        store = IndexStore.open(Path(tmp) / "pool.db")
        try:
            collection = store.repository.add_collection(str(resolve_root(corpus_root)))
            Indexer(store, default_registry(), analyzer).run(collection.id)
            for method in METHODS:
                ranker = ranker_factory(method, store, collection.id, analyzer)()
                service = search_service(store, analyzer, ranker)
                for query in queries:
                    page = service.search(
                        collection.id, query.text, file_type=query.file_type, limit=depth
                    )
                    for rank, result in enumerate(page.results, start=1):
                        key = (query.query_id, result.paths[0], result.unit_number)
                        candidate = candidates.setdefault(
                            key,
                            Candidate(
                                query,
                                result.paths[0],
                                result.unit_number,
                                rank,
                                result.snippet.text.replace("\n", " "),
                            ),
                        )
                        candidate.found_by.append(method)
                        candidate.best_rank = min(candidate.best_rank, rank)
        finally:
            store.close()
    order = {q.query_id: i for i, q in enumerate(queries)}
    rows = sorted(
        candidates.values(), key=lambda c: (order[c.query.query_id], c.file, c.unit_number)
    )
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(HEADER)
        for c in rows:
            writer.writerow(
                [
                    c.query.query_id,
                    c.file,
                    c.unit_number,
                    "",
                    ";".join(c.found_by),
                    c.best_rank,
                    c.query.text,
                    c.snippet,
                ]
            )
    return len(rows)
