import os
import sys
from pathlib import Path

import pytest

import slidefind.indexing.scanner as scanner_module
from slidefind.indexing import RootUnavailableError, resolve_root, scan_folder
from slidefind.parsing import default_registry
from tests.integration.indexing_support import can_symlink

REGISTRY = default_registry()


def touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_recursive_sorted_scan_with_metadata(tmp_path: Path) -> None:
    touch(tmp_path / "b.pdf", b"12345")
    touch(tmp_path / "A.PPTX")
    touch(tmp_path / "sub" / "z" / "deep.pdf")
    touch(tmp_path / "sub" / "a.pptx")
    touch(tmp_path / "Z dir with space" / "résumé.pdf")
    (tmp_path / "empty").mkdir()

    result = scan_folder(tmp_path, REGISTRY)

    assert [f.path for f in result.files] == [
        "A.PPTX",
        "Z dir with space/résumé.pdf",
        "b.pdf",
        "sub/a.pptx",
        "sub/z/deep.pdf",
    ]
    by_path = {f.path: f for f in result.files}
    stat = (tmp_path / "b.pdf").stat()
    assert (by_path["b.pdf"].size, by_path["b.pdf"].mtime_ns) == (5, stat.st_mtime_ns)
    assert by_path["sub/z/deep.pdf"].absolute == tmp_path / "sub" / "z" / "deep.pdf"
    assert result.root == tmp_path.resolve()
    assert result.complete and result.issues == () and result.unsupported == ()


def test_unsupported_and_lock_files_are_listed_not_scanned(tmp_path: Path) -> None:
    touch(tmp_path / "notes.txt")
    touch(tmp_path / "old.ppt")
    touch(tmp_path / "~$deck.pptx")
    touch(tmp_path / "sub" / "~$paper.pdf")
    touch(tmp_path / "README")
    touch(tmp_path / "deck.pptx")

    result = scan_folder(tmp_path, REGISTRY)

    assert [f.path for f in result.files] == ["deck.pptx"]
    assert result.unsupported == (
        "README",
        "notes.txt",
        "old.ppt",
        "sub/~$paper.pdf",
        "~$deck.pptx",
    )
    assert result.issues == ()


def test_scan_is_deterministic(tmp_path: Path) -> None:
    for name in ("c.pdf", "a.pdf", "b/x.pdf", "b/a.pptx", "aa/z.pdf"):
        touch(tmp_path / name)
    assert scan_folder(tmp_path, REGISTRY) == scan_folder(tmp_path, REGISTRY)


def test_missing_root_and_file_root(tmp_path: Path) -> None:
    with pytest.raises(RootUnavailableError, match="not available"):
        scan_folder(tmp_path / "missing", REGISTRY)
    file_root = touch(tmp_path / "file.pdf")
    with pytest.raises(RootUnavailableError, match="not a directory"):
        resolve_root(file_root)


def test_unreadable_root_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(path: Path) -> list[os.DirEntry[str]]:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(scanner_module, "_list_directory", denied)
    with pytest.raises(RootUnavailableError, match="cannot list collection root"):
        scan_folder(tmp_path, REGISTRY)


def test_unreadable_subdirectory_is_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    touch(tmp_path / "ok.pdf")
    touch(tmp_path / "locked" / "inside.pdf")
    real = scanner_module._list_directory

    def denied(path: Path) -> list[os.DirEntry[str]]:
        if Path(path).name == "locked":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(scanner_module, "_list_directory", denied)
    result = scan_folder(tmp_path, REGISTRY)

    assert [f.path for f in result.files] == ["ok.pdf"]
    assert result.protected == ("locked",)
    assert not result.complete
    assert result.is_protected("locked/inside.pdf")
    assert result.is_protected("locked")
    assert not result.is_protected("lockedness.pdf")  # prefix match is per path segment


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX, non-root")
def test_real_permission_denied_directory(tmp_path: Path) -> None:
    touch(tmp_path / "ok.pdf")
    locked = tmp_path / "locked"
    touch(locked / "inside.pdf")
    locked.chmod(0)
    try:
        result = scan_folder(tmp_path, REGISTRY)
    finally:
        locked.chmod(0o755)
    assert [f.path for f in result.files] == ["ok.pdf"]
    assert result.protected == ("locked",)


# --- symlinks ----------------------------------------------------------------------------


@pytest.fixture
def symlinks(tmp_path: Path) -> None:
    if not can_symlink(tmp_path):
        pytest.skip("symlinks are not available on this system")


@pytest.mark.usefixtures("symlinks")
def test_file_symlink_escaping_the_root_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = touch(tmp_path / "outside" / "secret.pdf")
    touch(root / "inside.pdf")
    (root / "link.pdf").symlink_to(outside)

    result = scan_folder(root, REGISTRY)

    assert [f.path for f in result.files] == ["inside.pdf"]
    assert [(i.path, i.kind) for i in result.issues] == [("link.pdf", "symlink_escape")]


@pytest.mark.usefixtures("symlinks")
def test_directory_symlink_escaping_the_root_is_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "root"
    touch(tmp_path / "outside" / "secret.pdf")
    touch(root / "inside.pdf")
    (root / "escape").symlink_to(tmp_path / "outside", target_is_directory=True)

    result = scan_folder(root, REGISTRY)

    assert [f.path for f in result.files] == ["inside.pdf"]
    assert [(i.path, i.kind) for i in result.issues] == [("escape", "symlink_escape")]


@pytest.mark.usefixtures("symlinks")
def test_symlink_loop_terminates(tmp_path: Path) -> None:
    root = tmp_path / "root"
    touch(root / "sub" / "a.pdf")
    (root / "sub" / "back").symlink_to(root, target_is_directory=True)
    (root / "self").symlink_to(root / "self-target-missing")  # broken link

    result = scan_folder(root, REGISTRY)

    assert [f.path for f in result.files] == ["sub/a.pdf"]
    kinds = {(i.path, i.kind) for i in result.issues}
    assert ("sub/back", "symlink_directory_not_followed") in kinds
    assert ("self", "broken_symlink") in kinds


@pytest.mark.usefixtures("symlinks")
def test_file_symlink_inside_the_root_is_indexed_under_its_own_path(tmp_path: Path) -> None:
    root = tmp_path / "root"
    target = touch(root / "real.pdf", b"content")
    (root / "alias.pdf").symlink_to(target)

    result = scan_folder(root, REGISTRY)

    assert [f.path for f in result.files] == ["alias.pdf", "real.pdf"]
    assert all(f.size == 7 for f in result.files)
    assert result.issues == ()


def make_junction(link: Path, target: Path) -> None:
    """A Windows directory junction (needs no special privilege)."""
    if sys.platform != "win32":  # also tells mypy the rest is Windows-only
        raise RuntimeError("junctions exist only on Windows")
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory junctions")
def test_windows_junction_escaping_the_root_is_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "root"
    touch(tmp_path / "outside" / "secret.pdf")
    touch(root / "inside.pdf")
    make_junction(root / "escape", tmp_path / "outside")
    make_junction(root / "loop", root)
    assert (root / "escape" / "secret.pdf").exists()  # the junction really works

    result = scan_folder(root, REGISTRY)

    assert [f.path for f in result.files] == ["inside.pdf"]
    assert {(i.path, i.kind) for i in result.issues} == {
        ("escape", "symlink_escape"),
        ("loop", "symlink_directory_not_followed"),
    }


@pytest.mark.usefixtures("symlinks")
def test_root_given_through_a_symlink_is_resolved(tmp_path: Path) -> None:
    real_root = tmp_path / "real-root"
    touch(real_root / "a.pdf")
    link_root = tmp_path / "link-root"
    link_root.symlink_to(real_root, target_is_directory=True)

    result = scan_folder(link_root, REGISTRY)

    assert result.root == real_root.resolve()
    assert [f.path for f in result.files] == ["a.pdf"]


def test_indexing_package_runs_no_sql_scores_nothing_and_does_not_tokenize() -> None:
    import ast

    package = Path(scanner_module.__file__).parent
    for source in sorted(package.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module)
        assert "sqlite3" not in imported, source.name
        assert not any(name.startswith("slidefind.ranking") for name in imported), source.name
        # Only the command-line entry point picks the analyzer implementation.
        if source.name != "__main__.py":
            assert not any(name.startswith("slidefind.analysis") for name in imported), source.name
