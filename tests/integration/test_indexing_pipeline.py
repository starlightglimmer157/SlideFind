"""Incremental indexing over the real parsers, analyzer and SQLite index."""

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

import slidefind.index.writer as writer_module
import slidefind.indexing.pipeline as pipeline_module
import slidefind.indexing.scanner as scanner_module
from slidefind.index import IndexStore, NotFoundError, encode_positions
from slidefind.indexing import Indexer, IndexReport, RootUnavailableError
from slidefind.models import FieldName
from slidefind.parsing import ParserRegistry, PptxParser
from tests.fixtures.builders import corrupt_zip_copy
from tests.integration.indexing_support import (
    ANALYZER,
    AnalyzerV2,
    CountingRegistry,
    PdfParserV2,
    bump_mtime,
    dump,
    orphan_documents,
    pdf,
    pptx,
    rewrite,
    run,
    searchable,
    table_counts,
)

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "library"
    folder.mkdir()
    return folder


@pytest.fixture
def store(tmp_path: Path) -> Iterator[IndexStore]:
    with IndexStore.open(tmp_path / "index.db") as opened:
        yield opened


@pytest.fixture
def collection(store: IndexStore, root: Path) -> int:
    return store.repository.add_collection(str(root)).id


def unit_texts(
    store: IndexStore, collection_id: int, path: str
) -> list[tuple[int, str, dict[FieldName, str]]]:
    record = store.repository.get_file(collection_id, path)
    assert record is not None and record.document_id is not None
    count = store.repository.count_units(record.document_id)
    units = [store.repository.find_unit(record.document_id, n) for n in range(1, count + 1)]
    texts = store.repository.unit_texts([u.id for u in units if u is not None])
    return [(u.number, u.kind, texts[u.id]) for u in units if u is not None]


# --- initial indexing ---------------------------------------------------------------------


def test_initial_indexing_of_a_mixed_folder(store: IndexStore, root: Path, collection: int) -> None:
    shutil.copy(FIXTURES / "sample.pdf", root / "sample.pdf")
    shutil.copy(FIXTURES / "sample.pptx", root / "sample.pptx")
    pptx(
        root / "sub" / "deck.pptx",
        [("Graph Search", "breadth first", "speaker hint"), (None, "untitled body", None)],
        title="Deck",
    )
    (root / "notes.txt").write_text("not indexed", encoding="utf-8")

    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert (report.discovered, report.indexed, report.unchanged, report.failed) == (3, 3, 0, 0)
    assert (report.unsupported, report.relinked, report.removed) == (1, 0, 0)
    assert report.complete and report.processed == 3
    assert sorted(registry.parsed) == ["deck.pptx", "sample.pdf", "sample.pptx"]
    assert [f.path for f in store.repository.list_files(collection)] == [
        "sample.pdf",
        "sample.pptx",
        "sub/deck.pptx",
    ]
    assert store.reader.stats(collection).unit_count == 6

    pdf_units = unit_texts(store, collection, "sample.pdf")
    assert [(n, kind) for n, kind, _ in pdf_units] == [(1, "page"), (2, "page")]
    assert pdf_units[0][2]["doc_title"] == "SlideFind PDF Fixture"
    assert pdf_units[0][2]["body"].startswith("Dijkstra finds shortest paths")
    assert pdf_units[1][2]["body"] == ""  # the empty page is kept as a unit

    deck = unit_texts(store, collection, "sub/deck.pptx")
    assert [(n, kind) for n, kind, _ in deck] == [(1, "slide"), (2, "slide")]
    assert deck[0][2] == {
        "doc_title": "Deck",
        "title": "Graph Search",
        "body": "breadth first",
        "notes": "speaker hint",
    }
    assert deck[1][2]["title"] == ""

    document = store.repository.get_document(
        store.repository.get_file(collection, "sample.pdf").document_id  # type: ignore[union-attr, arg-type]
    )
    assert document.file_type == "pdf"
    assert document.metadata["title"] == "SlideFind PDF Fixture"
    assert document.fingerprint.startswith("pdf-1/pypdfium2-")
    assert document.fingerprint.endswith(ANALYZER.version)


def test_postings_carry_the_analyzer_positions(
    store: IndexStore, root: Path, collection: int
) -> None:
    # Page 1 of sample.pdf, by hand from the B2 rules:
    # Dijkstra(0) finds(1) shortest(2) paths(3) in(4) a(5) weighted(6) graph(7)
    # Technical(8) tokens(9) C++(10) TCP/IP(11; tcp 11, ip 12) O(n log n)(13; o 13, n 14,
    # log 15, n 16)
    shutil.copy(FIXTURES / "sample.pdf", root / "sample.pdf")
    run(store, collection)
    record = store.repository.get_file(collection, "sample.pdf")
    assert record is not None and record.document_id is not None
    page = store.repository.find_unit(record.document_id, 1)
    assert page is not None

    def positions(term: str, space: str) -> tuple[int, ...]:
        found = [
            p
            for p in store.reader.postings(collection, term, space)  # type: ignore[arg-type]
            if p.unit_id == page.id
        ]
        assert len(found) == 1 and found[0].field == "body", (term, found)
        return found[0].positions

    assert positions("dijkstra", "exact") == (0,)
    assert positions("graph", "exact") == (7,)
    assert positions("c++", "exact") == (10,)
    assert positions("tcp/ip", "exact") == (11,)
    assert positions("tcp", "exact") == (11,)
    assert positions("ip", "exact") == (12,)
    assert positions("n", "exact") == (14, 16)
    assert positions("path", "stem") == (3,)  # "paths" stemmed
    assert positions("find", "stem") == (1,)
    assert store.reader.field_lengths([page.id])[page.id]["body"] == 17  # positions, not tokens


# --- incremental changes ------------------------------------------------------------------


def test_second_run_parses_nothing_and_reads_nothing(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "alpha page")
    pptx(root / "b.pptx", [("Beta", "beta body", None)], title="B")
    run(store, collection)
    before = dump(store, collection)

    hashed: list[str] = []
    real_hash = pipeline_module.file_sha256

    def counting_hash(path: Path) -> str:
        hashed.append(path.name)
        return real_hash(path)

    monkeypatch.setattr(pipeline_module, "file_sha256", counting_hash)
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == [] and hashed == []
    assert (report.unchanged, report.indexed, report.relinked, report.failed) == (2, 0, 0, 0)
    assert dump(store, collection) == before


def test_modified_file_is_reindexed_and_old_content_disappears(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "original wording")
    run(store, collection)
    assert searchable(store, collection, "original") == {("a.pdf", 1)}

    pdf(root / "a.pdf", "replacement wording", "second page")
    bump_mtime(root / "a.pdf")
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == ["a.pdf"]
    assert (report.indexed, report.unchanged, report.documents_deleted) == (1, 0, 1)
    assert searchable(store, collection, "original") == set()
    assert searchable(store, collection, "replacement") == {("a.pdf", 1)}
    assert searchable(store, collection, "second") == {("a.pdf", 2)}
    assert table_counts(store)["documents"] == 1
    assert orphan_documents(store) == 0


def test_deleted_file_is_removed(store: IndexStore, root: Path, collection: int) -> None:
    pdf(root / "keep.pdf", "kept text")
    pdf(root / "gone.pdf", "vanishing text")
    run(store, collection)

    (root / "gone.pdf").unlink()
    report = run(store, collection)

    assert (report.removed, report.documents_deleted, report.unchanged) == (1, 1, 1)
    assert [f.path for f in store.repository.list_files(collection)] == ["keep.pdf"]
    assert searchable(store, collection, "vanishing") == set()
    assert searchable(store, collection, "kept") == {("keep.pdf", 1)}
    assert orphan_documents(store) == 0


def test_new_file_is_indexed(store: IndexStore, root: Path, collection: int) -> None:
    pdf(root / "a.pdf", "first file")
    run(store, collection)
    pptx(root / "b.pptx", [("New", "newcomer slide", None)], title="B")
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == ["b.pptx"]
    assert (report.indexed, report.unchanged) == (1, 1)
    assert searchable(store, collection, "newcomer") == {("b.pptx", 1)}


def test_touched_file_is_hashed_and_relinked_without_parsing(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "steady content")
    run(store, collection)
    document_before = store.repository.get_file(collection, "a.pdf").document_id  # type: ignore[union-attr]

    bump_mtime(root / "a.pdf")  # same bytes, new modification time
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == []
    assert (report.relinked, report.indexed, report.unchanged) == (1, 0, 0)
    record = store.repository.get_file(collection, "a.pdf")
    assert record is not None and record.document_id == document_before
    assert record.mtime_ns == (root / "a.pdf").stat().st_mtime_ns
    # The next run is a plain skip again.
    assert run(store, collection).unchanged == 1


def test_renamed_file_keeps_its_document(store: IndexStore, root: Path, collection: int) -> None:
    pdf(root / "old name.pdf", "renamed content")
    run(store, collection)
    document_before = store.repository.get_file(collection, "old name.pdf").document_id  # type: ignore[union-attr]

    (root / "new").mkdir()
    (root / "old name.pdf").rename(root / "new" / "new name.pdf")
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == []
    assert (report.relinked, report.removed, report.documents_deleted) == (1, 1, 0)
    record = store.repository.get_file(collection, "new/new name.pdf")
    assert record is not None and record.document_id == document_before
    assert searchable(store, collection, "renamed") == {("new/new name.pdf", 1)}


def test_parser_fingerprint_change_reparses_only_that_type(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "pdf words")
    shutil.copy(root / "a.pdf", root / "a-copy.pdf")
    pptx(root / "b.pptx", [("Slide", "pptx words", None)], title="B")
    run(store, collection)

    upgraded = CountingRegistry([PdfParserV2(), PptxParser()])
    report = run(store, collection, upgraded)

    # Two PDF files with identical bytes: parsed once, the copy is relinked.
    assert upgraded.parsed == ["a-copy.pdf"]
    assert (report.indexed, report.relinked, report.unchanged) == (1, 1, 1)
    fingerprints = {d[1] for d in dump(store, collection)["documents"]}
    assert f"pdf-2-test+{ANALYZER.version}" in fingerprints
    assert not any(fp.startswith("pdf-1/") for fp in fingerprints)
    assert run(store, collection, upgraded).unchanged == 3


def test_analyzer_fingerprint_change_reparses_everything(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "pdf words")
    pptx(root / "b.pptx", [("Slide", "pptx words", None)], title="B")
    run(store, collection)

    registry = CountingRegistry()
    report = run(store, collection, registry, analyzer=AnalyzerV2())

    assert sorted(registry.parsed) == ["a.pdf", "b.pptx"]
    assert report.indexed == 2
    assert all(d[1].endswith("+analyzer-2-test") for d in dump(store, collection)["documents"])


# --- duplicates ---------------------------------------------------------------------------


def test_duplicates_share_one_document_and_postings(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "twin content")
    shutil.copy(root / "a.pdf", root / "b.pdf")
    (root / "sub").mkdir()
    shutil.copy(root / "a.pdf", root / "sub" / "c.pdf")
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == ["a.pdf"]
    assert (report.indexed, report.relinked, report.duplicates) == (1, 2, 2)
    assert table_counts(store)["documents"] == 1
    assert store.reader.stats(collection).unit_count == 1  # counted once
    assert len(store.reader.postings(collection, "twin", "exact")) == 1
    assert searchable(store, collection, "twin") == {("a.pdf", 1), ("b.pdf", 1), ("sub/c.pdf", 1)}


def test_adding_a_duplicate_later_does_not_duplicate_content(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "twin content")
    run(store, collection)
    before = table_counts(store)

    shutil.copy(root / "a.pdf", root / "b.pdf")
    registry = CountingRegistry()
    report = run(store, collection, registry)

    assert registry.parsed == []
    assert (report.relinked, report.duplicates) == (1, 1)
    after = table_counts(store)
    assert after["files"] == before["files"] + 1
    assert {k: v for k, v in after.items() if k != "files"} == {
        k: v for k, v in before.items() if k != "files"
    }


def test_deleting_duplicates_keeps_the_document_until_the_last(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "twin content")
    shutil.copy(root / "a.pdf", root / "b.pdf")
    run(store, collection)

    (root / "a.pdf").unlink()
    first = run(store, collection)
    assert (first.removed, first.documents_deleted) == (1, 0)
    assert searchable(store, collection, "twin") == {("b.pdf", 1)}

    (root / "b.pdf").unlink()
    last = run(store, collection)
    assert (last.removed, last.documents_deleted) == (1, 1)
    assert searchable(store, collection, "twin") == set()
    assert table_counts(store)["documents"] == 0
    assert table_counts(store)["terms"] == 0


# --- the stale-content regression ------------------------------------------------------------


def test_failed_reparse_removes_stale_content_immediately(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "zebra stripes")
    pdf(root / "other.pdf", "unrelated page")
    run(store, collection)
    assert searchable(store, collection, "zebra") == {("a.pdf", 1)}

    pdf(root / "a.pdf", "zebra modified")  # modify ...
    rewrite(root / "a.pdf", b"%PDF-1.7 this is no longer a readable PDF")  # ... then corrupt

    seen_during_run: list[set[tuple[str, int]]] = []

    def check(progress: IndexReport) -> None:
        # Just after a.pdf was handled, before other.pdf and the end-of-run cleanup.
        if progress.processed == 1 and progress.current == "a.pdf":
            seen_during_run.append(searchable(store, collection, "zebra"))

    report = run(store, collection, on_progress=check)

    assert seen_during_run == [set()]  # not searchable even while the run continues
    assert searchable(store, collection, "zebra") == set()
    assert (report.failed, report.unchanged, report.documents_deleted) == (1, 1, 1)
    assert [(i.path, i.kind) for i in report.issues] == [("a.pdf", "parse_error")]
    record = store.repository.get_file(collection, "a.pdf")
    assert record is not None
    assert (record.status, record.document_id) == ("error", None)
    assert "a.pdf" in (record.error or "")
    assert orphan_documents(store) == 0
    assert table_counts(store)["documents"] == 1
    assert searchable(store, collection, "unrelated") == {("other.pdf", 1)}


def test_failed_reparse_keeps_content_a_duplicate_still_uses(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "zebra stripes")
    shutil.copy(root / "a.pdf", root / "b.pdf")
    run(store, collection)

    rewrite(root / "a.pdf", b"%PDF-1.7 broken")
    report = run(store, collection)

    assert (report.failed, report.documents_deleted) == (1, 0)
    assert searchable(store, collection, "zebra") == {("b.pdf", 1)}
    assert store.repository.get_file(collection, "a.pdf").document_id is None  # type: ignore[union-attr]
    assert table_counts(store)["documents"] == 1
    assert orphan_documents(store) == 0


def test_a_failed_file_that_is_fixed_is_indexed_again(
    store: IndexStore, root: Path, collection: int
) -> None:
    (root / "a.pdf").write_bytes(b"not a pdf")
    first = run(store, collection)
    assert first.failed == 1

    registry = CountingRegistry()
    second = run(store, collection, registry)  # unchanged: not parsed again
    assert registry.parsed == []
    assert second.failed == 1
    assert [i.kind for i in second.issues] == ["still_failing"]

    pdf(root / "a.pdf", "fixed content")
    bump_mtime(root / "a.pdf")
    third = run(store, collection)
    assert (third.indexed, third.failed) == (1, 0)
    assert searchable(store, collection, "fixed") == {("a.pdf", 1)}


# --- errors ---------------------------------------------------------------------------------


def test_bad_files_do_not_stop_good_files(store: IndexStore, root: Path, collection: int) -> None:
    pdf(root / "good.pdf", "good words")
    shutil.copy(FIXTURES / "corrupt.pdf", root / "corrupt.pdf")
    pptx(root / "good.pptx", [("Good", "good slide", None)], title="G")
    corrupt_zip_copy(root / "good.pptx", root / "broken.pptx")
    (root / "empty.pdf").write_bytes(b"")
    (root / "~$good.pptx").write_bytes(b"\x05lock" + b"\x00" * 40)
    (root / "readme.md").write_text("text", encoding="utf-8")

    report = run(store, collection)

    assert (report.discovered, report.indexed, report.failed, report.unsupported) == (5, 2, 3, 2)
    failures = {i.path: i.kind for i in report.issues}
    assert failures == {
        "broken.pptx": "parse_error",
        "corrupt.pdf": "parse_error",
        "empty.pdf": "parse_error",
    }
    messages = {i.path: i.message for i in report.issues}
    assert "empty (zero bytes)" in messages["empty.pdf"]
    assert "corrupt" in messages["broken.pptx"]
    assert searchable(store, collection, "good") == {("good.pdf", 1), ("good.pptx", 1)}
    statuses = {f.path: f.status for f in store.repository.list_files(collection)}
    assert statuses == {
        "broken.pptx": "error",
        "corrupt.pdf": "error",
        "empty.pdf": "error",
        "good.pdf": "indexed",
        "good.pptx": "indexed",
    }


def test_unreadable_file_is_a_failure_that_unlinks_stale_content(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "secret content")
    pdf(root / "b.pdf", "open content")
    run(store, collection)
    pdf(root / "a.pdf", "secret changed")
    bump_mtime(root / "a.pdf")

    real_hash = pipeline_module.file_sha256

    def denied(path: Path) -> str:
        if path.name == "a.pdf":
            raise PermissionError(13, "Permission denied", str(path))
        return real_hash(path)

    monkeypatch.setattr(pipeline_module, "file_sha256", denied)
    report = run(store, collection)

    assert report.failed == 1
    assert [(i.path, i.kind) for i in report.issues] == [("a.pdf", "read_error")]
    assert searchable(store, collection, "secret") == set()
    assert searchable(store, collection, "open") == {("b.pdf", 1)}
    assert orphan_documents(store) == 0


def test_file_whose_metadata_cannot_be_read_keeps_its_record(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "kept despite error")
    run(store, collection)
    real_stat = scanner_module._stat

    def failing(path: str):  # type: ignore[no-untyped-def]
        if path.endswith("a.pdf"):
            raise PermissionError(13, "Permission denied", path)
        return real_stat(path)

    monkeypatch.setattr(scanner_module, "_stat", failing)
    report = run(store, collection)

    assert (report.failed, report.removed, report.complete) == (1, 0, False)
    assert [i.kind for i in report.issues] == ["unreadable_file"]
    assert searchable(store, collection, "kept") == {("a.pdf", 1)}


def test_storage_failure_fails_one_file_without_partial_writes(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "alpha words")
    pdf(root / "b.pdf", "beta words", "beta page two")
    pdf(root / "c.pdf", "gamma words")
    calls = {"n": 0}
    real_encode = encode_positions

    def fail_inside_b(positions):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1 and failing["on"]:
            raise sqlite3.OperationalError("disk I/O error")
        return real_encode(positions)

    failing = {"on": False}
    monkeypatch.setattr(writer_module, "encode_positions", fail_inside_b)

    indexer = Indexer(store, CountingRegistry(), ANALYZER)
    real_upsert = indexer.writer.upsert_document

    def upsert(collection_id, content_hash, doc, analyzer):  # type: ignore[no-untyped-def]
        failing["on"] = "beta" in doc.units[0].fields.get("body", "")
        calls["n"] = 0
        return real_upsert(collection_id, content_hash, doc, analyzer)

    monkeypatch.setattr(indexer.writer, "upsert_document", upsert)
    report = indexer.run(collection)

    assert (report.indexed, report.failed) == (2, 1)
    assert [(i.path, i.kind) for i in report.issues] == [("b.pdf", "storage_error")]
    assert "disk I/O error" in report.issues[0].message
    # Nothing of b.pdf was written: no units, no terms.
    assert searchable(store, collection, "beta") == set()
    assert table_counts(store)["units"] == 2  # a.pdf and c.pdf, one page each
    assert table_counts(store)["documents"] == 2
    assert orphan_documents(store) == 0
    assert searchable(store, collection, "gamma") == {("c.pdf", 1)}


def test_file_changing_during_read_is_retried_next_run(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "first version")
    run(store, collection)
    pdf(root / "a.pdf", "second version")
    bump_mtime(root / "a.pdf")

    real_stat = scanner_module._stat  # the pipeline re-checks with the same function

    def moving(path: str):  # type: ignore[no-untyped-def]
        result = real_stat(path)
        return type("Stat", (), {"st_size": result.st_size + 1, "st_mtime_ns": result.st_mtime_ns})

    monkeypatch.setattr(pipeline_module, "_stat", moving)
    report = run(store, collection)
    assert [(i.path, i.kind) for i in report.issues] == [("a.pdf", "changed_during_read")]
    assert report.failed == 1
    record = store.repository.get_file(collection, "a.pdf")
    assert record is not None and record.status == "indexed"  # left as it was

    monkeypatch.undo()
    retry = run(store, collection)
    assert (retry.indexed, retry.failed) == (1, 0)
    assert searchable(store, collection, "second") == {("a.pdf", 1)}
    assert searchable(store, collection, "first") == set()


# --- the root -----------------------------------------------------------------------------


def test_missing_root_aborts_and_deletes_nothing(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "precious content")
    run(store, collection)
    before = dump(store, collection)

    moved = root.with_name("library-moved")
    root.rename(moved)
    with pytest.raises(RootUnavailableError, match="not available"):
        run(store, collection)
    assert dump(store, collection) == before

    moved.rename(root)
    assert run(store, collection).unchanged == 1


def test_root_that_is_a_file_is_rejected(store: IndexStore, tmp_path: Path) -> None:
    not_a_folder = tmp_path / "file.pdf"
    not_a_folder.write_bytes(b"x")
    collection = store.repository.add_collection(str(not_a_folder)).id
    with pytest.raises(RootUnavailableError, match="not a directory"):
        run(store, collection)
    assert table_counts(store)["files"] == 0


def test_unreadable_root_aborts_and_deletes_nothing(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "precious content")
    run(store, collection)
    before = dump(store, collection)
    real_list = scanner_module._list_directory

    def denied(path: Path):  # type: ignore[no-untyped-def]
        if Path(path).resolve() == root.resolve():
            raise PermissionError(13, "Permission denied", str(path))
        return real_list(path)

    monkeypatch.setattr(scanner_module, "_list_directory", denied)
    with pytest.raises(RootUnavailableError, match="cannot list"):
        run(store, collection)
    assert dump(store, collection) == before


def test_unreadable_subfolder_keeps_its_records(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "top.pdf", "top level")
    pdf(root / "locked" / "inner.pdf", "inner content")
    pdf(root / "locked" / "deep" / "deeper.pdf", "deeper content")
    run(store, collection)
    real_list = scanner_module._list_directory

    def denied(path: Path):  # type: ignore[no-untyped-def]
        if Path(path).name == "locked":
            raise PermissionError(13, "Permission denied", str(path))
        return real_list(path)

    monkeypatch.setattr(scanner_module, "_list_directory", denied)
    report = run(store, collection)

    assert (report.removed, report.complete) == (0, False)
    assert [(i.path, i.kind) for i in report.issues] == [("locked", "unreadable_directory")]
    assert searchable(store, collection, "inner") == {("locked/inner.pdf", 1)}
    assert searchable(store, collection, "deeper") == {("locked/deep/deeper.pdf", 1)}


def test_root_vanishing_during_the_run_removes_nothing(
    store: IndexStore, root: Path, collection: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf(root / "a.pdf", "first")
    pdf(root / "b.pdf", "second")
    run(store, collection)
    (root / "b.pdf").unlink()

    monkeypatch.setattr(pipeline_module, "root_available", lambda _root: False)
    report = run(store, collection)

    assert report.removed == 0 and not report.complete
    assert [i.kind for i in report.issues] == ["root_unavailable"]
    assert {f.path for f in store.repository.list_files(collection)} == {"a.pdf", "b.pdf"}


def test_unknown_collection(store: IndexStore) -> None:
    with pytest.raises(NotFoundError):
        run(store, 999)


@pytest.mark.parametrize("contents", ["empty", "unsupported only"])
def test_folders_without_supported_files(
    store: IndexStore, root: Path, collection: int, contents: str
) -> None:
    (root / "empty-dir").mkdir()
    if contents == "unsupported only":
        (root / "a.txt").write_text("x", encoding="utf-8")
        (root / "~$deck.pptx").write_bytes(b"lock")
    report = run(store, collection)

    assert (report.discovered, report.indexed, report.failed, report.removed) == (0, 0, 0, 0)
    assert report.unsupported == (2 if contents == "unsupported only" else 0)
    assert report.complete
    assert table_counts(store)["files"] == 0


# --- consistency ----------------------------------------------------------------------------


def build_library(root: Path) -> None:
    pdf(root / "algorithms.pdf", "Dijkstra's algorithm and O(n log n) sorting", "A* search")
    pptx(
        root / "lectures" / "graphs.pptx",
        [("Graph Search", "BFS and DFS over TCP/IP", "remember C++"), (None, "untitled", None)],
        title="Graphs",
    )
    pdf(root / "lectures" / "notes.pdf", "plain notes")
    shutil.copy(root / "algorithms.pdf", root / "copy of algorithms.pdf")
    shutil.copy(FIXTURES / "corrupt.pdf", root / "corrupt.pdf")


def apply_changes(root: Path) -> None:
    pdf(root / "lectures" / "notes.pdf", "revised notes with x_i and 3.14")  # modified
    bump_mtime(root / "lectures" / "notes.pdf")
    (root / "copy of algorithms.pdf").unlink()  # one duplicate deleted
    (root / "algorithms.pdf").rename(root / "renamed.pdf")  # renamed
    pptx(root / "new.pptx", [("Fresh", "brand new slide", "n²")], title="New")  # added
    shutil.copy(root / "new.pptx", root / "lectures" / "new twin.pptx")  # added duplicate
    rewrite(root / "lectures" / "graphs.pptx", b"PK\x03\x04 now corrupt")  # broken


def test_incremental_indexing_equals_a_clean_rebuild(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    build_library(root)
    with IndexStore.open(tmp_path / "incremental.db") as incremental:
        collection = incremental.repository.add_collection(str(root)).id
        run(incremental, collection)
        apply_changes(root)
        run(incremental, collection)
        run(incremental, collection)  # and an unchanged run on top
        incremental_dump = dump(incremental, collection)
        assert orphan_documents(incremental) == 0

    with IndexStore.open(tmp_path / "fresh.db") as fresh:
        fresh_collection = fresh.repository.add_collection(str(root)).id
        run(fresh, fresh_collection)
        fresh_dump = dump(fresh, fresh_collection)

    assert incremental_dump == fresh_dump
    files = {row[0]: row[3] for row in fresh_dump["files"]}
    assert files == {
        "corrupt.pdf": "error",
        "lectures/graphs.pptx": "error",
        "lectures/new twin.pptx": "indexed",
        "lectures/notes.pdf": "indexed",
        "new.pptx": "indexed",
        "renamed.pdf": "indexed",
    }


def test_interrupted_run_recovers_to_a_clean_rebuild(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    build_library(root)

    class Interrupted(Exception):
        pass

    def stop_after_two(progress: IndexReport) -> None:
        if progress.processed == 2:
            raise Interrupted

    with IndexStore.open(tmp_path / "interrupted.db") as store:
        collection = store.repository.add_collection(str(root)).id
        with pytest.raises(Interrupted):
            run(store, collection, on_progress=stop_after_two)
        assert len(store.repository.list_files(collection)) == 2
        run(store, collection)
        recovered = dump(store, collection)

    with IndexStore.open(tmp_path / "fresh.db") as fresh:
        fresh_collection = fresh.repository.add_collection(str(root)).id
        run(fresh, fresh_collection)
        assert recovered == dump(fresh, fresh_collection)


def test_runs_are_deterministic_and_survive_reopening(tmp_path: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    build_library(root)
    reports = []
    dumps = []
    for name in ("one.db", "two.db"):
        with IndexStore.open(tmp_path / name) as store:
            collection = store.repository.add_collection(str(root)).id
            report = run(store, collection)
            reports.append((report.discovered, report.indexed, report.relinked, report.failed,
                            report.duplicates, [(i.path, i.kind) for i in report.issues]))
            dumps.append(dump(store, collection))
    assert reports[0] == reports[1]
    assert dumps[0] == dumps[1]

    with IndexStore.open(tmp_path / "one.db") as reopened:
        collection = reopened.repository.list_collections()[0].id
        assert dump(reopened, collection) == dumps[0]
        registry = CountingRegistry()
        again = run(reopened, collection, registry)
        assert registry.parsed == []
        assert again.unchanged == 4  # every supported file except the failed one
        assert again.failed == 1


def test_full_run_reparses_each_distinct_content_once(
    store: IndexStore, root: Path, collection: int
) -> None:
    pdf(root / "a.pdf", "same words")
    shutil.copy(root / "a.pdf", root / "b.pdf")
    pptx(root / "c.pptx", [("Slide", "words", None)], title="C")
    (root / "bad.pdf").write_bytes(b"not a pdf")
    run(store, collection)
    before = dump(store, collection)

    registry = CountingRegistry()
    report = run(store, collection, registry, full=True)

    assert sorted(registry.parsed) == ["a.pdf", "bad.pdf", "c.pptx"]
    assert (report.indexed, report.relinked, report.failed, report.unchanged) == (2, 1, 1, 0)
    assert dump(store, collection) == before


def test_parser_registry_type_is_the_real_one() -> None:
    assert isinstance(CountingRegistry(), ParserRegistry)


def test_index_serves_every_read_the_search_layer_makes(
    store: IndexStore, root: Path, collection: int
) -> None:
    """B6's SearchService uses exactly these calls: reader.stats, reader.postings
    (stem space with token.stem, exact space with token.exact), reader.field_lengths,
    and repository get_collection, get_units, get_documents, document_paths,
    unit_texts. Check that a B5-built index answers all of them."""
    pptx(
        root / "deck.pptx",
        [("Heaps", "binary heaps", "a priority queue in practice")],
        title="Data Structures",
    )
    shutil.copy(root / "deck.pptx", root / "copy.pptx")
    run(store, collection)
    reader, repository = store.reader, store.repository

    assert repository.get_collection(collection).root == str(root)
    stats = reader.stats(collection)
    assert stats.unit_count == 1 and stats.avg_field_len["notes"] == 5.0

    # A bare term goes to the stem space as token.stem ("heaps" -> "heap").
    (heaps,) = ANALYZER.analyze("Heaps")
    assert (heaps.exact, heaps.stem) == ("heaps", "heap")
    stem_hits = reader.postings(collection, heaps.stem, "stem")
    assert {p.field for p in stem_hits} == {"title", "body"}
    assert reader.postings(collection, "heaps", "stem") == []  # never the raw word

    # A phrase goes to the exact space as token.exact, consecutive in one field.
    priority, queue = ANALYZER.analyze("priority queue")
    first = reader.postings(collection, priority.exact, "exact")
    second = reader.postings(collection, queue.exact, "exact")
    assert [(p.field, p.positions) for p in first] == [("notes", (1,))]
    assert [(p.field, p.positions) for p in second] == [("notes", (2,))]

    unit = stem_hits[0].unit_id
    assert reader.field_lengths([unit])[unit] == {
        "doc_title": 2,
        "title": 1,
        "body": 2,
        "notes": 5,
    }
    unit_record = repository.get_units([unit])[unit]
    assert (unit_record.number, unit_record.kind) == (1, "slide")
    document = repository.get_documents([unit_record.document_id])[unit_record.document_id]
    assert (document.file_type, document.title) == ("pptx", "Data Structures")
    assert repository.document_paths([document.id]) == {document.id: ["copy.pptx", "deck.pptx"]}
    assert repository.unit_texts([unit])[unit] == {
        "doc_title": "Data Structures",
        "title": "Heaps",
        "body": "binary heaps",
        "notes": "a priority queue in practice",
    }
