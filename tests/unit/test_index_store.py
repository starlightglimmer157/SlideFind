import sqlite3
import threading
from pathlib import Path

import pytest

from slidefind.index import IndexStore, StorageError
from slidefind.index.connection import schema_sql, transaction
from tests.unit.index_support import PARSER_VERSIONS, FakeAnalyzer, counts, document, unit


def schema_objects(connection: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return sorted(
        connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL"
        ).fetchall()
    )


def test_new_database_gets_exactly_the_frozen_schema(tmp_path: Path) -> None:
    reference = sqlite3.connect(tmp_path / "reference.db")
    reference.executescript(schema_sql())

    with IndexStore.open(tmp_path / "index.db") as store:
        assert schema_objects(store._connection) == schema_objects(reference)
    reference.close()


def test_every_connection_enforces_foreign_keys_and_uses_wal(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    with IndexStore.open(path) as first, IndexStore.open(path) as second:
        for store in (first, second):
            assert store._connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
            assert store._connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        with pytest.raises(sqlite3.IntegrityError):
            second._connection.execute(
                "INSERT INTO units(document_id, number, kind) VALUES (999, 1, 'page')"
            )


def test_reopening_keeps_data_and_does_not_reapply_schema(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    with IndexStore.open(path) as store:
        collection = store.repository.add_collection("C:/docs")
        writer = store.writer(PARSER_VERSIONS)
        writer.upsert_document(
            collection.id, "h1", document([unit(1, body="graphs and trees")]), FakeAnalyzer()
        )
        before = counts(store)
        postings = store.reader.postings(collection.id, "graph", "stem")

    with IndexStore.open(path) as reopened:
        assert counts(reopened) == before
        assert reopened.reader.postings(collection.id, "graph", "stem") == postings
        assert reopened.repository.list_collections()[0].root == "C:/docs"
        assert reopened.reader.stats(collection.id).unit_count == 1


def test_in_memory_database_works() -> None:
    with IndexStore.open(":memory:") as store:
        assert store.repository.add_collection("/tmp").id == 1


def test_foreign_database_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "other.db"
    other = sqlite3.connect(path)
    other.execute("CREATE TABLE something(x)")
    other.commit()
    other.close()

    with pytest.raises(StorageError, match="not a SlideFind index"):
        IndexStore.open(path)


def test_partial_schema_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "partial.db"
    partial = sqlite3.connect(path)
    partial.execute("CREATE TABLE collections(id INTEGER PRIMARY KEY, root TEXT UNIQUE NOT NULL)")
    partial.commit()
    partial.close()

    with pytest.raises(StorageError, match="found \\['collections'\\]"):
        IndexStore.open(path)


def test_unopenable_path_raises_storage_error(tmp_path: Path) -> None:
    with pytest.raises(StorageError, match="cannot open index database"):
        IndexStore.open(tmp_path / "missing-folder" / "index.db")


def test_file_that_is_not_sqlite_raises_storage_error(tmp_path: Path) -> None:
    path = tmp_path / "notes.db"
    path.write_bytes(b"this is a text file, not an SQLite database\n" * 100)
    with pytest.raises(StorageError, match="cannot open index database"):
        IndexStore.open(path)
    assert path.read_bytes().startswith(b"this is a text file")  # left untouched


def test_folder_path_raises_storage_error(tmp_path: Path) -> None:
    with pytest.raises(StorageError, match="cannot open index database"):
        IndexStore.open(tmp_path)


def test_store_cannot_be_used_from_another_thread(tmp_path: Path) -> None:
    errors: list[BaseException] = []
    with IndexStore.open(tmp_path / "index.db") as store:

        def use() -> None:
            try:
                store.repository.list_collections()
            except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
                errors.append(exc)

        worker = threading.Thread(target=use)
        worker.start()
        worker.join()
    assert len(errors) == 1 and isinstance(errors[0], sqlite3.ProgrammingError)


def test_nested_transaction_rolls_back_only_inner_work(tmp_path: Path) -> None:
    with IndexStore.open(tmp_path / "index.db") as store:
        connection = store._connection
        with transaction(connection):
            connection.execute("INSERT INTO collections(root) VALUES ('outer')")
            with pytest.raises(RuntimeError), transaction(connection):
                connection.execute("INSERT INTO collections(root) VALUES ('inner')")
                raise RuntimeError("inner failure")
        assert [c.root for c in store.repository.list_collections()] == ["outer"]


def test_snapshot_hides_concurrent_commits_until_it_ends(tmp_path: Path) -> None:
    path = tmp_path / "index.db"
    with IndexStore.open(path) as searcher, IndexStore.open(path) as indexer:
        collection = indexer.repository.add_collection("root")
        writer = indexer.writer(PARSER_VERSIONS)
        writer.upsert_document(collection.id, "h1", document([unit(1, body="a")]), FakeAnalyzer())

        with searcher.snapshot():
            assert searcher.reader.stats(collection.id).unit_count == 1
            writer.upsert_document(
                collection.id,
                "h2",
                document([unit(1, body="b"), unit(2, body="c")]),
                FakeAnalyzer(),
            )
            # Still the state from when the snapshot started.
            assert searcher.reader.stats(collection.id).unit_count == 1
            assert searcher.reader.postings(collection.id, "b", "exact") == []

        assert searcher.reader.stats(collection.id).unit_count == 3
