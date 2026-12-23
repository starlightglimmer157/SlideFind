"""Build small indexes for search tests with the real B2 analyzer and B3 writer.

Documents are written directly with SqliteIndexWriter and linked with
Repository.put_file, so these tests do not depend on the B5 pipeline.
"""

from collections.abc import Mapping, Sequence

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore
from slidefind.models import CorpusStats, FieldName, ParsedDocument, ParsedUnit, Posting, Space

ANALYZER = TextAnalyzer()
PARSER_VERSIONS = {"pdf": "pdf-test", "pptx": "pptx-test"}


def add_document(
    store: IndexStore,
    collection_id: int,
    path: str | Sequence[str],
    units: Sequence[Mapping[FieldName, str]],
    *,
    file_type: str = "pdf",
    title: str = "Doc",
    content_hash: str | None = None,
) -> int:
    """Write a document (one unit per mapping) and link it to ``path``."""
    paths = [path] if isinstance(path, str) else list(path)
    kind = "page" if file_type == "pdf" else "slide"
    document = ParsedDocument(
        file_type=file_type,  # type: ignore[arg-type]
        title=title,
        metadata={},
        units=[
            ParsedUnit(number=n, kind=kind, fields=dict(fields))  # type: ignore[arg-type]
            for n, fields in enumerate(units, start=1)
        ],
        warnings=[],
    )
    writer = store.writer(PARSER_VERSIONS)
    document_id = writer.upsert_document(
        collection_id, content_hash or paths[0], document, ANALYZER
    )
    for linked in paths:
        store.repository.put_file(
            collection_id, linked, size=1, mtime_ns=1, status="indexed", document_id=document_id
        )
    return document_id


def unit_id(store: IndexStore, document_id: int, number: int = 1) -> int:
    unit = store.repository.find_unit(document_id, number)
    assert unit is not None
    return unit.id


class RecordingReader:
    """Wraps an IndexReader and records every postings lookup."""

    def __init__(self, inner: object) -> None:
        self.inner = inner
        self.calls: list[tuple[str, Space]] = []

    def stats(self, collection_id: int) -> CorpusStats:
        return self.inner.stats(collection_id)  # type: ignore[attr-defined, no-any-return]

    def postings(self, collection_id: int, term: str, space: Space) -> list[Posting]:
        self.calls.append((term, space))
        return self.inner.postings(collection_id, term, space)  # type: ignore[attr-defined, no-any-return]

    def field_lengths(self, unit_ids: Sequence[int]) -> Mapping[int, Mapping[FieldName, int]]:
        return self.inner.field_lengths(unit_ids)  # type: ignore[attr-defined, no-any-return]
