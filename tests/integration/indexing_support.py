"""Helpers for the indexing tests: fixture builders, counting wrappers, index dumps.

Dumps are keyed by file path, unit number, field and term, never by row id,
so an incrementally updated index can be compared with a clean rebuild.
The dump reads the database with test-only SQL.
"""

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore, decode_positions
from slidefind.indexing import Indexer, IndexReport
from slidefind.models import ParsedDocument
from slidefind.parsing import ParserRegistry, PdfParser, PptxParser
from tests.fixtures.builders import add_content_slide, build_pdf, new_presentation, save

ANALYZER = TextAnalyzer()


class CountingRegistry(ParserRegistry):
    """The real parsers, counting how often parse() is called."""

    def __init__(self, parsers: Sequence[Any] = ()) -> None:
        super().__init__(parsers or [PdfParser(), PptxParser()])
        self.parsed: list[str] = []

    def parse(self, path: Path) -> ParsedDocument:
        self.parsed.append(path.name)
        return super().parse(path)


class PdfParserV2(PdfParser):
    version = "pdf-2-test"


class AnalyzerV2(TextAnalyzer):
    version = "analyzer-2-test"


def run(
    store: IndexStore,
    collection_id: int,
    registry: ParserRegistry | None = None,
    analyzer: TextAnalyzer = ANALYZER,
    **kwargs: Any,
) -> IndexReport:
    return Indexer(store, registry or CountingRegistry(), analyzer).run(collection_id, **kwargs)


def pdf(path: Path, *pages: str | None, title: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return build_pdf(path, list(pages), title=title)


def pptx(path: Path, slides: Sequence[tuple[str | None, str, str | None]], title: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    presentation = new_presentation(title=title)
    for slide_title, body, notes in slides:
        add_content_slide(presentation, slide_title, body, notes=notes)
    return save(presentation, path)


def bump_mtime(path: Path, seconds: int = 5) -> None:
    """Move the modification time forward so a change is visible to the scan."""
    stat = path.stat()
    new = stat.st_mtime_ns + seconds * 1_000_000_000
    os.utime(path, ns=(new, new))


def rewrite(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    bump_mtime(path)


def searchable(store: IndexStore, collection_id: int, word: str) -> set[tuple[str, int]]:
    """(path, unit number) of every file whose content contains ``word``.

    Looks the word up the way search will: analyze it, then read the stem-space
    postings through the public reader and repository.
    """
    tokens = ANALYZER.analyze(word)
    assert tokens, word
    unit_ids = {
        posting.unit_id
        for token in tokens
        for posting in store.reader.postings(collection_id, token.stem, "stem")
    }
    units = store.repository.get_units(sorted(unit_ids))
    paths = store.repository.document_paths(sorted({u.document_id for u in units.values()}))
    return {(path, unit.number) for unit in units.values() for path in paths[unit.document_id]}


def dump(store: IndexStore, collection_id: int) -> dict[str, Any]:
    """Everything a search could see, keyed by path, unit number, field and term."""
    connection = store._connection
    files = connection.execute(
        "SELECT f.path, f.size, f.mtime_ns, f.status, f.error, d.content_hash "
        "FROM files f LEFT JOIN documents d ON d.id = f.document_id "
        "WHERE f.collection_id = ? ORDER BY f.path",
        (collection_id,),
    ).fetchall()
    documents = connection.execute(
        "SELECT content_hash, fingerprint, file_type, title, metadata FROM documents "
        "WHERE collection_id = ? ORDER BY content_hash",
        (collection_id,),
    ).fetchall()
    fields = connection.execute(
        "SELECT d.content_hash, u.number, u.kind, uf.field, uf.text, uf.length "
        "FROM units u JOIN documents d ON d.id = u.document_id "
        "LEFT JOIN unit_fields uf ON uf.unit_id = u.id "
        "WHERE d.collection_id = ? ORDER BY 1, 2, 4",
        (collection_id,),
    ).fetchall()
    postings = sorted(
        (content_hash, number, field, space, term, decode_positions(blob))
        for content_hash, number, field, space, term, blob in connection.execute(
            "SELECT d.content_hash, u.number, p.field, t.space, t.term, p.positions "
            "FROM postings p JOIN terms t ON t.id = p.term_id JOIN units u ON u.id = p.unit_id "
            "JOIN documents d ON d.id = u.document_id WHERE d.collection_id = ?",
            (collection_id,),
        )
    )
    terms = connection.execute("SELECT space, term FROM terms ORDER BY 1, 2").fetchall()
    return {
        "files": files,
        "documents": documents,
        "fields": fields,
        "postings": postings,
        "terms": terms,
        "stats": store.reader.stats(collection_id),
    }


def table_counts(store: IndexStore) -> dict[str, int]:
    connection = store._connection
    return {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("documents", "files", "units", "unit_fields", "terms", "postings")
    }


def orphan_documents(store: IndexStore) -> int:
    """Documents no file links to. Always 0 after a run."""
    return int(
        store._connection.execute(
            "SELECT COUNT(*) FROM documents WHERE id NOT IN "
            "(SELECT document_id FROM files WHERE document_id IS NOT NULL)"
        ).fetchone()[0]
    )


def can_symlink(tmp: Path) -> bool:
    target = tmp / "_probe_target"
    target.write_text("x")
    try:
        (tmp / "_probe_link").symlink_to(target)
    except (OSError, NotImplementedError):
        return False
    finally:
        target.unlink()
    (tmp / "_probe_link").unlink()
    return True
