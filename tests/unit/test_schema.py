import sqlite3
from pathlib import Path

import pytest

SCHEMA_PATH = Path(__file__).parents[2] / "slidefind" / "index" / "schema.sql"
EXPECTED_TABLES = {
    "collections",
    "documents",
    "files",
    "postings",
    "terms",
    "unit_fields",
    "units",
}


def load_schema(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path)
    connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return connection


def test_schema_loads_with_expected_tables_and_pragmas(tmp_path: Path) -> None:
    with load_schema(tmp_path / "index.sqlite3") as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }

        assert EXPECTED_TABLES <= tables
        assert {"postings_unit", "units_document"} <= indexes
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_document_delete_cascades_content_and_nulls_file_link(tmp_path: Path) -> None:
    with load_schema(tmp_path / "index.sqlite3") as connection:
        collection_id = connection.execute(
            "INSERT INTO collections(root) VALUES (?)", (str(tmp_path),)
        ).lastrowid
        assert collection_id is not None
        document_id = connection.execute(
            """INSERT INTO documents(
                   collection_id, content_hash, fingerprint, file_type, title, metadata
               ) VALUES (?, 'hash', 'parser+analyzer', 'pdf', 'Fixture', '{}')""",
            (collection_id,),
        ).lastrowid
        assert document_id is not None
        file_id = connection.execute(
            """INSERT INTO files(
                   collection_id, document_id, path, size, mtime_ns, status
               ) VALUES (?, ?, 'fixture.pdf', 10, 20, 'indexed')""",
            (collection_id, document_id),
        ).lastrowid
        unit_id = connection.execute(
            "INSERT INTO units(document_id, number, kind) VALUES (?, 1, 'page')",
            (document_id,),
        ).lastrowid
        assert file_id is not None
        assert unit_id is not None
        connection.execute(
            """INSERT INTO unit_fields(unit_id, field, text, length)
               VALUES (?, 'body', 'apple', 1)""",
            (unit_id,),
        )
        term_id = connection.execute(
            "INSERT INTO terms(space, term) VALUES ('stem', 'appl')"
        ).lastrowid
        assert term_id is not None
        connection.execute(
            """INSERT INTO postings(term_id, unit_id, field, positions)
               VALUES (?, ?, 'body', ?)""",
            (term_id, unit_id, b"\x00"),
        )

        connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))

        assert (
            connection.execute(
                "SELECT document_id FROM files WHERE id = ?", (file_id,)
            ).fetchone()
            == (None,)
        )
        assert connection.execute("SELECT COUNT(*) FROM units").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM unit_fields").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM postings").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM terms").fetchone() == (1,)


def test_collection_delete_cascades_documents_and_files(tmp_path: Path) -> None:
    with load_schema(tmp_path / "index.sqlite3") as connection:
        collection_id = connection.execute(
            "INSERT INTO collections(root) VALUES (?)", (str(tmp_path),)
        ).lastrowid
        assert collection_id is not None
        document_id = connection.execute(
            """INSERT INTO documents(
                   collection_id, content_hash, fingerprint, file_type, title, metadata
               ) VALUES (?, 'hash', 'v1', 'pptx', 'Fixture', '{}')""",
            (collection_id,),
        ).lastrowid
        assert document_id is not None
        connection.execute(
            """INSERT INTO files(collection_id, document_id, path, status)
               VALUES (?, ?, 'fixture.pptx', 'indexed')""",
            (collection_id, document_id),
        )

        connection.execute("DELETE FROM collections WHERE id = ?", (collection_id,))

        assert connection.execute("SELECT COUNT(*) FROM documents").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM files").fetchone() == (0,)


def test_foreign_keys_reject_orphan_documents(tmp_path: Path) -> None:
    with load_schema(tmp_path / "index.sqlite3") as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO documents(
                       collection_id, content_hash, fingerprint, file_type, title, metadata
                   ) VALUES (999, 'hash', 'v1', 'pdf', 'Orphan', '{}')"""
            )
