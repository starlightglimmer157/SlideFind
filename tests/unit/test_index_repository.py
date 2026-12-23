import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import slidefind
from slidefind.index import (
    AlreadyExistsError,
    Collection,
    IndexStore,
    NotFoundError,
    UnitRecord,
)
from tests.unit.index_support import (
    NO_ORPHANS,
    PARSER_VERSIONS,
    FakeAnalyzer,
    counts,
    document,
    orphans,
    unit,
)

ANALYZER = FakeAnalyzer()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[IndexStore]:
    with IndexStore.open(tmp_path / "index.db") as opened:
        yield opened


# --- collections ---------------------------------------------------------------------


def test_collections(store: IndexStore) -> None:
    repo = store.repository
    first = repo.add_collection("C:/lectures")
    second = repo.add_collection("/home/me/slides")

    assert first == Collection(1, "C:/lectures")
    assert repo.get_collection(second.id) == second
    assert repo.find_collection("C:/lectures") == first
    assert repo.find_collection("C:/other") is None
    assert repo.list_collections() == [first, second]
    with pytest.raises(AlreadyExistsError, match="already registered"):
        repo.add_collection("C:/lectures")
    with pytest.raises(NotFoundError, match="collection 99"):
        repo.get_collection(99)
    assert len(repo.list_collections()) == 2


# --- files ---------------------------------------------------------------------------


def test_put_file_inserts_updates_relinks_and_unlinks(store: IndexStore) -> None:
    repo = store.repository
    collection = repo.add_collection("root")
    writer = store.writer(PARSER_VERSIONS)
    doc_a = writer.upsert_document(collection.id, "a", document([unit(1, body="a")]), ANALYZER)
    doc_b = writer.upsert_document(collection.id, "b", document([unit(1, body="b")]), ANALYZER)

    created = repo.put_file(
        collection.id, "x.pdf", size=10, mtime_ns=100, status="indexed", document_id=doc_a
    )
    assert (created.size, created.mtime_ns, created.status, created.error) == (
        10,
        100,
        "indexed",
        None,
    )
    assert created.document_id == doc_a
    assert created.fingerprint == f"pdf-test-1+{ANALYZER.version}"

    relinked = repo.put_file(
        collection.id, "x.pdf", size=11, mtime_ns=200, status="indexed", document_id=doc_b
    )
    assert relinked.id == created.id
    assert (relinked.size, relinked.mtime_ns, relinked.document_id) == (11, 200, doc_b)

    failed = repo.put_file(
        collection.id, "x.pdf", size=12, mtime_ns=300, status="error", error="corrupt PDF"
    )
    assert failed.id == created.id
    assert (failed.status, failed.error, failed.document_id, failed.fingerprint) == (
        "error",
        "corrupt PDF",
        None,
        None,
    )
    assert counts(store)["files"] == 1


def test_put_file_validation(store: IndexStore) -> None:
    repo = store.repository
    first = repo.add_collection("first")
    second = repo.add_collection("second")
    doc = store.writer(PARSER_VERSIONS).upsert_document(first.id, "h", document([]), ANALYZER)

    with pytest.raises(NotFoundError, match="collection 77"):
        repo.put_file(77, "a.pdf", size=1, mtime_ns=1, status="indexed")
    with pytest.raises(NotFoundError, match="document 555"):
        repo.put_file(first.id, "a.pdf", size=1, mtime_ns=1, status="indexed", document_id=555)
    with pytest.raises(ValueError, match="belongs to collection"):
        repo.put_file(second.id, "a.pdf", size=1, mtime_ns=1, status="indexed", document_id=doc)
    with pytest.raises(ValueError, match="status"):
        repo.put_file(first.id, "a.pdf", size=1, mtime_ns=1, status="")
    assert counts(store)["files"] == 0


def test_list_get_and_delete_files(store: IndexStore) -> None:
    repo = store.repository
    first = repo.add_collection("first")
    second = repo.add_collection("second")
    for path in ("b.pdf", "a.pdf", "sub/c.pptx"):
        repo.put_file(first.id, path, size=None, mtime_ns=None, status="pending")
    repo.put_file(second.id, "a.pdf", size=1, mtime_ns=1, status="pending")

    assert [f.path for f in repo.list_files(first.id)] == ["a.pdf", "b.pdf", "sub/c.pptx"]
    assert repo.get_file(first.id, "missing.pdf") is None
    assert repo.delete_files(first.id, ["a.pdf", "nope.pdf"]) == 1
    assert [f.path for f in repo.list_files(first.id)] == ["b.pdf", "sub/c.pptx"]
    assert [f.path for f in repo.list_files(second.id)] == ["a.pdf"]  # other collection intact
    assert repo.delete_files(first.id, []) == 0


# --- documents -----------------------------------------------------------------------


def test_document_lookup(store: IndexStore) -> None:
    repo = store.repository
    collection = repo.add_collection("root")
    doc_id = store.writer(PARSER_VERSIONS).upsert_document(
        collection.id,
        "abc",
        document([unit(1), unit(2)], title="Deck", file_type="pptx"),
        ANALYZER,
    )

    found = repo.find_document(collection.id, "abc")
    assert found is not None and found.id == doc_id
    assert (found.title, found.file_type) == ("Deck", "pptx")
    assert repo.find_document(collection.id, "zzz") is None
    assert repo.get_documents([doc_id, 404]) == {doc_id: found}
    assert repo.count_units(doc_id) == 2
    with pytest.raises(NotFoundError, match="document 404"):
        repo.get_document(404)


def test_document_paths_include_every_id(store: IndexStore) -> None:
    repo = store.repository
    collection = repo.add_collection("root")
    writer = store.writer(PARSER_VERSIONS)
    shared = writer.upsert_document(collection.id, "s", document([]), ANALYZER)
    lonely = writer.upsert_document(collection.id, "l", document([]), ANALYZER)
    for path in ("z/copy.pdf", "a/orig.pdf"):
        repo.put_file(collection.id, path, size=1, mtime_ns=1, status="indexed", document_id=shared)

    assert repo.document_paths([shared, lonely, 999]) == {
        shared: ["a/orig.pdf", "z/copy.pdf"],
        lonely: [],
        999: [],
    }


def test_delete_unreferenced_documents(store: IndexStore) -> None:
    repo = store.repository
    collection = repo.add_collection("root")
    other = repo.add_collection("other")
    writer = store.writer(PARSER_VERSIONS)
    linked = writer.upsert_document(
        collection.id, "linked", document([unit(1, body="keep")]), ANALYZER
    )
    unlinked = writer.upsert_document(
        collection.id, "unlinked", document([unit(1, body="drop me")]), ANALYZER
    )
    failed = writer.upsert_document(
        collection.id, "failed", document([unit(1, body="stale")]), ANALYZER
    )
    elsewhere = writer.upsert_document(other.id, "x", document([unit(1, body="other")]), ANALYZER)
    repo.put_file(
        collection.id, "keep.pdf", size=1, mtime_ns=1, status="indexed", document_id=linked
    )
    repo.put_file(
        collection.id, "broken.pdf", size=1, mtime_ns=1, status="error", error="parse failed"
    )  # unlinked: stale content must go

    assert repo.delete_unreferenced_documents(collection.id) == 2

    assert set(repo.get_documents([linked, unlinked, failed, elsewhere])) == {linked, elsewhere}
    assert store.reader.postings(collection.id, "drop", "exact") == []
    assert store.reader.postings(collection.id, "stale", "exact") == []
    assert len(store.reader.postings(other.id, "other", "exact")) == 1  # untouched
    assert orphans(store) == NO_ORPHANS
    assert repo.delete_unreferenced_documents(collection.id) == 0


# --- units -----------------------------------------------------------------------------


def test_units_and_unit_text(store: IndexStore) -> None:
    repo = store.repository
    collection = repo.add_collection("root")
    doc_id = store.writer(PARSER_VERSIONS).upsert_document(
        collection.id,
        "h",
        document(
            [
                unit(1, title="Intro", body="Hello world", kind="slide"),
                unit(2, notes="Only notes", kind="slide"),
            ],
            file_type="pptx",
        ),
        ANALYZER,
    )
    first = repo.find_unit(doc_id, 1)
    second = repo.find_unit(doc_id, 2)
    assert first is not None and second is not None
    assert first == UnitRecord(first.id, doc_id, 1, "slide")
    assert repo.find_unit(doc_id, 3) is None
    assert repo.get_units([second.id, first.id, 9_999]) == {first.id: first, second.id: second}
    assert repo.unit_texts([first.id, second.id, 9_999]) == {
        first.id: {"doc_title": "", "title": "Intro", "body": "Hello world", "notes": ""},
        second.id: {"doc_title": "", "title": "", "body": "", "notes": "Only notes"},
    }


def test_unit_text_is_stored_exactly(store: IndexStore) -> None:
    repo = store.repository
    collection = repo.add_collection("root")
    body = "Line one\n\tTabbed\u00a0cell \u2014 ligature \ufb01 and emoji \U0001f600\n"
    doc_id = store.writer(PARSER_VERSIONS).upsert_document(
        collection.id, "h", document([unit(1, body=body)]), ANALYZER
    )
    record = repo.find_unit(doc_id, 1)
    assert record is not None
    assert repo.unit_texts([record.id])[record.id]["body"] == body


# --- boundaries ------------------------------------------------------------------------


def test_only_the_index_package_uses_sqlite() -> None:
    package_root = Path(slidefind.__file__).parent
    offenders = []
    for source in sorted(package_root.rglob("*.py")):
        if source.parent.name == "index" and source.parent.parent == package_root:
            continue
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(name.split(".")[0] == "sqlite3" for name in names):
                offenders.append(str(source.relative_to(package_root)))
    assert offenders == []


def test_index_does_not_import_analysis_parsing_or_ranking() -> None:
    index_dir = Path(slidefind.__file__).parent / "index"
    forbidden = (
        "slidefind.analysis",
        "slidefind.parsing",
        "slidefind.ranking",
        "slidefind.search",
        "slidefind.indexing",
        "slidefind.api",
        "snowballstemmer",
    )
    for source in sorted(index_dir.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                assert not node.module.startswith(forbidden), (source.name, node.module)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden), (source.name, alias.name)
