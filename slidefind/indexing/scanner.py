"""Recursive, deterministic folder scan with symlink and containment checks.

The scanner only lists files and reads their metadata. It never opens file
contents, parses, hashes or touches the index.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from slidefind.parsing import ParserRegistry

# Issue kinds reported by the scanner.
ISSUE_UNREADABLE_DIRECTORY = "unreadable_directory"
ISSUE_UNREADABLE_FILE = "unreadable_file"
ISSUE_SYMLINK_ESCAPE = "symlink_escape"
ISSUE_SYMLINK_DIRECTORY = "symlink_directory_not_followed"
ISSUE_BROKEN_SYMLINK = "broken_symlink"
ISSUE_SPECIAL_FILE = "not_a_regular_file"


class IndexingError(Exception):
    """Base class for indexing errors."""


class RootUnavailableError(IndexingError):
    """The collection root is missing, not a directory, or cannot be listed.

    Raised before anything is written, so no indexed data is deleted.
    """


@dataclass(frozen=True)
class ScannedFile:
    """A supported file found by the scan."""

    path: str  # relative to the root, "/" separated: the key stored in files.path
    absolute: Path  # where it was found (a file symlink is kept as the link path)
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class FileIssue:
    """Something about one path that the user should know.

    ``path`` is relative to the root and "/" separated; "." is the root itself.
    """

    path: str
    kind: str
    message: str


@dataclass(frozen=True)
class ScanResult:
    root: Path  # the resolved root
    files: tuple[ScannedFile, ...]  # supported files, sorted by path
    unsupported: tuple[str, ...]  # unsupported types and Office lock files, sorted
    issues: tuple[FileIssue, ...]
    # Paths (files or directories) that exist but could not be read. Index
    # records at or under them are kept: they are not known to have vanished.
    protected: tuple[str, ...]

    @property
    def complete(self) -> bool:
        """False if part of the tree could not be read."""
        return not self.protected

    def is_protected(self, path: str) -> bool:
        return any(path == p or path.startswith(p + "/") for p in self.protected)


def resolve_root(root: str | os.PathLike[str]) -> Path:
    """The absolute, symlink-free root. Raises RootUnavailableError."""
    try:
        resolved = Path(root).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise RootUnavailableError(f"collection root is not available: {root} ({exc})") from exc
    if not resolved.is_dir():
        raise RootUnavailableError(f"collection root is not a directory: {resolved}")
    return resolved


def root_available(root: Path) -> bool:
    """Cheap re-check used before deleting records of vanished files."""
    try:
        with os.scandir(root) as entries:
            next(entries, None)
    except OSError:
        return False
    return True


def is_within(path: Path, root: Path) -> bool:
    """True if the resolved ``path`` is ``root`` or inside it."""
    return path == root or path.is_relative_to(root)


def _stat(path: str) -> os.stat_result:
    """os.stat, following symlinks. Separate so tests can simulate failures."""
    return os.stat(path)


def _list_directory(path: Path) -> list[os.DirEntry[str]]:
    with os.scandir(path) as entries:
        return sorted(entries, key=lambda entry: entry.name)


def _is_link(entry: os.DirEntry[str]) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)  # Python 3.12+
    return bool(is_junction and is_junction())


def scan_folder(root: str | os.PathLike[str], registry: ParserRegistry) -> ScanResult:
    """List every file under ``root`` recursively.

    - Directories are visited in name order; files are returned sorted by path.
    - Directory symlinks and junctions are never followed.
    - A file symlink is used only if its target is a regular file inside the root.
    - Any directory whose resolved path is outside the root, or was already
      visited, is skipped (escape or loop protection).
    - Unreadable directories and files are reported and marked protected.
    Raises RootUnavailableError if the root itself cannot be listed.
    """
    base = resolve_root(root)
    try:
        top_entries = _list_directory(base)
    except OSError as exc:
        raise RootUnavailableError(f"cannot list collection root {base}: {exc}") from exc

    files: list[ScannedFile] = []
    unsupported: list[str] = []
    issues: list[FileIssue] = []
    protected: list[str] = []
    visited = {base}
    pending: list[tuple[str, Path, list[os.DirEntry[str]]]] = [("", base, top_entries)]

    while pending:
        rel_dir, abs_dir, entries = pending.pop()
        subdirectories: list[tuple[str, Path]] = []
        for entry in entries:
            rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
            try:
                if _is_link(entry):
                    _handle_link(entry, rel, base, registry, files, unsupported, issues)
                elif entry.is_dir(follow_symlinks=False):
                    subdirectories.append((rel, Path(entry.path)))
                elif entry.is_file(follow_symlinks=False):
                    _handle_file(entry.path, rel, registry, files, unsupported, issues, protected)
                else:
                    issues.append(FileIssue(rel, ISSUE_SPECIAL_FILE, "not a regular file; skipped"))
            except OSError as exc:
                issues.append(FileIssue(rel, ISSUE_UNREADABLE_FILE, f"cannot read entry: {exc}"))
                protected.append(rel)

        # Push in reverse so directories are processed in name order.
        for rel, path in reversed(subdirectories):
            try:
                real = path.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                issues.append(FileIssue(rel, ISSUE_UNREADABLE_DIRECTORY, f"cannot resolve: {exc}"))
                protected.append(rel)
                continue
            if not is_within(real, base):
                issues.append(
                    FileIssue(rel, ISSUE_SYMLINK_ESCAPE, f"resolves outside the root to {real}")
                )
                continue
            if real in visited:
                issues.append(
                    FileIssue(rel, ISSUE_SYMLINK_DIRECTORY, "already visited (loop); skipped")
                )
                continue
            visited.add(real)
            try:
                children = _list_directory(path)
            except OSError as exc:
                issues.append(
                    FileIssue(rel, ISSUE_UNREADABLE_DIRECTORY, f"cannot list directory: {exc}")
                )
                protected.append(rel)
                continue
            pending.append((rel, path, children))

    files.sort(key=lambda f: f.path)
    unsupported.sort()
    issues.sort(key=lambda issue: (issue.path, issue.kind))
    return ScanResult(
        root=base,
        files=tuple(files),
        unsupported=tuple(unsupported),
        issues=tuple(issues),
        protected=tuple(sorted(set(protected))),
    )


def _handle_file(
    path: str,
    rel: str,
    registry: ParserRegistry,
    files: list[ScannedFile],
    unsupported: list[str],
    issues: list[FileIssue],
    protected: list[str],
) -> None:
    if registry.parser_for(Path(path)) is None:
        unsupported.append(rel)  # unsupported type or Office lock file: not an error
        return
    try:
        stat = _stat(path)
    except OSError as exc:
        issues.append(FileIssue(rel, ISSUE_UNREADABLE_FILE, f"cannot read file metadata: {exc}"))
        protected.append(rel)
        return
    files.append(ScannedFile(rel, Path(path), stat.st_size, stat.st_mtime_ns))


def _handle_link(
    entry: os.DirEntry[str],
    rel: str,
    base: Path,
    registry: ParserRegistry,
    files: list[ScannedFile],
    unsupported: list[str],
    issues: list[FileIssue],
) -> None:
    try:
        target = Path(entry.path).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        issues.append(FileIssue(rel, ISSUE_BROKEN_SYMLINK, f"link target is unavailable: {exc}"))
        return
    if not is_within(target, base):
        issues.append(FileIssue(rel, ISSUE_SYMLINK_ESCAPE, f"points outside the root to {target}"))
        return
    if target.is_dir():
        issues.append(
            FileIssue(rel, ISSUE_SYMLINK_DIRECTORY, "directory links are not followed")
        )
        return
    if not target.is_file():
        issues.append(FileIssue(rel, ISSUE_SPECIAL_FILE, "link target is not a regular file"))
        return
    # Inside the root: index it under the link's own path. Identical content
    # under two paths becomes one shared document.
    _handle_file(entry.path, rel, registry, files, unsupported, issues, [])
