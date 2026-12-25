"""The ``python -m slidefind.indexing`` and ``python -m slidefind.search`` commands.

Includes a folder name with spaces and non-ASCII characters (SPEC B10 edge cases)
and the error paths: missing folder, missing database, unusable database.
"""

from pathlib import Path

import pytest

from slidefind.indexing.__main__ import main as index_main
from slidefind.search.__main__ import main as search_main
from tests.integration.indexing_support import pdf


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    root = tmp_path / "Lecture notes ü 2026"
    graphs = root / "講義 ノート" / "グラフ.pdf"
    pdf(graphs, "Dijkstra shortest path on weighted graphs", title="Graphs")
    pdf(root / "sorting.pdf", "Merge sort and quicksort", title="Sorting")
    return root


def test_index_then_search_a_folder_with_spaces_and_unicode(
    folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "my index.db"
    assert index_main([str(db), str(folder)]) == 0
    out = capsys.readouterr().out
    assert f"collection 1: {folder.resolve()}" in out
    assert "indexed=2" in out and "failed=0" in out and "complete=True" in out

    assert index_main([str(db), str(folder)]) == 0  # incremental: nothing to re-parse
    assert "unchanged=2 indexed=0" in capsys.readouterr().out

    assert search_main([str(db), "1", "dijkstra"]) == 0
    out = capsys.readouterr().out
    assert "total=1" in out
    assert "1. グラフ.pdf page 1" in out


def test_index_rejects_a_missing_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "index.db"
    assert index_main([str(db), str(tmp_path / "nowhere")]) == 2
    assert "collection root is not available" in capsys.readouterr().err
    assert not db.exists()


def test_search_does_not_create_a_missing_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "missing.db"
    assert search_main([str(db), "1", "graph"]) == 2
    assert capsys.readouterr().err.strip() == f"index database not found: {db}"
    assert not db.exists()


def test_search_reports_an_unknown_collection(
    folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "index.db"
    assert index_main([str(db), str(folder)]) == 0
    capsys.readouterr()
    assert search_main([str(db), "7", "graph"]) == 2
    assert "collection 7 does not exist" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["index", "search"])
def test_unusable_database_gives_one_line_error(
    command: str, folder: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "notes.db"
    db.write_text("not a database\n" * 100, encoding="utf-8")
    if command == "index":
        code = index_main([str(db), str(folder)])
    else:
        code = search_main([str(db), "1", "graph"])
    assert code == 2
    err = capsys.readouterr().err.strip()
    assert err.startswith(f"cannot open index database {db}")
    assert len(err.splitlines()) == 1
