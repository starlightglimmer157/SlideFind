"""Incremental indexing of one collection (docs/SPEC.md, "Incremental indexing").

    scan -> change detection -> parse -> analyze + write (B3) -> relink -> cleanup

This module coordinates the parser registry (B1), the analyzer (B2) and the
index store (B3). It runs no SQL and never tokenizes text itself: the B3
writer calls the analyzer.
"""

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from slidefind.index import FileRecord, IndexStore, make_fingerprint
from slidefind.models import Analyzer, ParseError
from slidefind.parsing import ParserRegistry

from .scanner import (
    ISSUE_UNREADABLE_FILE,
    FileIssue,
    ScannedFile,
    ScanResult,
    _stat,
    root_available,
    scan_folder,
)

STATUS_INDEXED = "indexed"
STATUS_ERROR = "error"

ISSUE_PARSE_ERROR = "parse_error"
ISSUE_READ_ERROR = "read_error"
ISSUE_CHANGED_DURING_READ = "changed_during_read"
ISSUE_STORAGE_ERROR = "storage_error"
ISSUE_STILL_FAILING = "still_failing"
ISSUE_PARSER_WARNING = "parser_warning"
ISSUE_ROOT_UNAVAILABLE = "root_unavailable"

HASH_CHUNK = 1024 * 1024


@dataclass
class IndexReport:
    """Counts for one indexing run. Every supported file lands in exactly one of
    unchanged, indexed, relinked or failed; ``duplicates`` overlaps them.
    """

    collection_id: int
    discovered: int = 0  # supported files found by the scan
    processed: int = 0  # supported files handled so far
    unchanged: int = 0  # skipped: size, mtime and fingerprint all match
    indexed: int = 0  # parsed and written
    relinked: int = 0  # content already indexed: linked without parsing
    failed: int = 0  # could not be indexed (parse, read, storage, still failing)
    duplicates: int = 0  # files whose content is identical to another file's
    unsupported: int = 0  # unsupported types and Office lock files
    removed: int = 0  # file records deleted because the file vanished
    documents_deleted: int = 0  # documents removed because no file links to them
    complete: bool = True  # False if part of the tree could not be read
    current: str | None = None  # path being processed, while running
    issues: list[FileIssue] = field(default_factory=list)


ProgressCallback = Callable[[IndexReport], None]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class Indexer:
    """Runs incremental indexing of a collection on one IndexStore.

    Single-threaded: use it from the thread that opened ``store``.
    """

    def __init__(self, store: IndexStore, registry: ParserRegistry, analyzer: Analyzer) -> None:
        self.store = store
        self.registry = registry
        self.analyzer = analyzer
        # ParsedDocument.file_type is the extension without the dot ("pdf", "pptx").
        self.parser_versions = {
            extension.lstrip(".").lower(): parser.version
            for parser in registry.parsers
            for extension in parser.extensions
        }
        self.writer = store.writer(self.parser_versions)

    def fingerprint_for(self, path: Path) -> str:
        parser = self.registry.parser_for(path)
        if parser is None:  # pragma: no cover - the scanner only yields supported files
            raise ValueError(f"no parser for {path}")
        return make_fingerprint(parser.version, self.analyzer.version)

    def run(
        self,
        collection_id: int,
        *,
        full: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> IndexReport:
        """Bring the index of one collection up to date with its folder.

        ``full=True`` re-parses every supported file, including unchanged and
        previously failed ones. Raises NotFoundError for an unknown collection
        and RootUnavailableError if the root cannot be listed; in both cases
        nothing is written.
        """
        repository = self.store.repository
        collection = repository.get_collection(collection_id)
        report = IndexReport(collection_id=collection_id)
        scan = scan_folder(collection.root, self.registry)  # may raise RootUnavailableError

        report.discovered = len(scan.files)
        report.unsupported = len(scan.unsupported)
        report.complete = scan.complete
        report.issues.extend(scan.issues)
        # A supported file that exists but cannot be read counts as failed. Links
        # that are not followed and unreadable directories are reported only.
        report.failed += sum(1 for issue in scan.issues if issue.kind == ISSUE_UNREADABLE_FILE)
        _notify(on_progress, report)

        existing = {record.path: record for record in repository.list_files(collection_id)}
        written: set[str] = set()  # content hashes parsed and written in this run
        for scanned in scan.files:
            report.current = scanned.path
            _notify(on_progress, report)  # "now processing <path>"
            self._index_file(
                collection_id, scanned, existing.get(scanned.path), full, written, report
            )
            report.processed += 1
            _notify(on_progress, report)
        report.current = None

        self._remove_vanished(collection_id, scan, existing, report)
        report.documents_deleted += repository.delete_unreferenced_documents(collection_id)
        report.duplicates = self._count_duplicates(collection_id)
        report.issues.sort(key=lambda issue: (issue.path, issue.kind))
        _notify(on_progress, report)
        return report

    # --- one file --------------------------------------------------------------------

    def _index_file(
        self,
        collection_id: int,
        scanned: ScannedFile,
        record: FileRecord | None,
        full: bool,
        written: set[str],
        report: IndexReport,
    ) -> None:
        repository = self.store.repository
        previous_document = record.document_id if record is not None else None
        fingerprint = self.fingerprint_for(scanned.absolute)
        same_stat = (
            record is not None
            and record.size == scanned.size
            and record.mtime_ns == scanned.mtime_ns
        )

        # Step 2: same size, mtime and fingerprint: skip without reading the file.
        if not full and same_stat and record is not None:
            if record.status == STATUS_INDEXED and record.fingerprint == fingerprint:
                report.unchanged += 1
                return
            if record.status == STATUS_ERROR:
                report.failed += 1
                report.issues.append(
                    FileIssue(
                        scanned.path,
                        ISSUE_STILL_FAILING,
                        f"unchanged since it last failed: {record.error}",
                    )
                )
                return

        # Step 3: hash. A file that cannot be read is a failure (stale content unlinked).
        try:
            content_hash = file_sha256(scanned.absolute)
        except OSError as exc:
            self._fail(collection_id, scanned, ISSUE_READ_ERROR, f"cannot read file: {exc}", report)
            return
        if self._changed_since_scan(scanned):
            self._changed_during_read(scanned, report)
            return

        # Content already indexed with this fingerprint (a duplicate, a rename or a
        # touched file): link to it without parsing. A full run reuses only what it
        # wrote itself, so every distinct content is parsed once.
        existing_document = repository.find_document(collection_id, content_hash)
        reusable = (
            existing_document is not None
            and existing_document.fingerprint == fingerprint
            and (not full or content_hash in written)
        )
        if reusable and existing_document is not None:
            self._link(collection_id, scanned, existing_document.id, previous_document, report)
            report.relinked += 1
            return

        # Step 4: parse and write, then relink.
        try:
            parsed = self.registry.parse(scanned.absolute)
        except ParseError as exc:
            self._fail(collection_id, scanned, ISSUE_PARSE_ERROR, str(exc), report)
            return
        if self._changed_since_scan(scanned):
            self._changed_during_read(scanned, report)
            return
        try:
            # The writer analyzes every field with the analyzer and writes the
            # document in one transaction: all of it or none of it.
            document_id = self.writer.upsert_document(
                collection_id, content_hash, parsed, self.analyzer
            )
            written.add(content_hash)
            self._link(collection_id, scanned, document_id, previous_document, report)
        except Exception as exc:  # one storage failure must not stop the job
            self._fail(
                collection_id,
                scanned,
                ISSUE_STORAGE_ERROR,
                f"could not index document ({type(exc).__name__}: {exc})",
                report,
            )
            return
        report.indexed += 1
        report.issues.extend(
            FileIssue(scanned.path, ISSUE_PARSER_WARNING, warning) for warning in parsed.warnings
        )

    def _link(
        self,
        collection_id: int,
        scanned: ScannedFile,
        document_id: int,
        previous_document: int | None,
        report: IndexReport,
    ) -> None:
        """Point the file at ``document_id``. If it pointed at another document
        that nothing links to any more, that old content is deleted now, so it
        is not searchable next to the new version for the rest of the run."""
        repository = self.store.repository
        repository.put_file(
            collection_id,
            scanned.path,
            size=scanned.size,
            mtime_ns=scanned.mtime_ns,
            status=STATUS_INDEXED,
            document_id=document_id,
        )
        if previous_document is not None and previous_document != document_id:
            report.documents_deleted += repository.delete_unreferenced_documents(collection_id)

    def _fail(
        self,
        collection_id: int,
        scanned: ScannedFile,
        kind: str,
        message: str,
        report: IndexReport,
    ) -> None:
        """Step 6: record the error and unlink stale content, immediately.

        Unlinking alone would leave the old document searchable until cleanup,
        so documents that no file links to any more are deleted right away. A
        document still linked from a duplicate file is kept.
        """
        repository = self.store.repository
        try:
            repository.put_file(
                collection_id,
                scanned.path,
                size=scanned.size,
                mtime_ns=scanned.mtime_ns,
                status=STATUS_ERROR,
                error=message,
                document_id=None,
            )
            report.documents_deleted += repository.delete_unreferenced_documents(collection_id)
        except Exception as exc:  # pragma: no cover - storage broken: still report the file
            message = f"{message}; and the error could not be recorded ({exc})"
        report.failed += 1
        report.issues.append(FileIssue(scanned.path, kind, message))

    def _changed_since_scan(self, scanned: ScannedFile) -> bool:
        try:
            now = _stat(str(scanned.absolute))
        except OSError:
            return True
        return now.st_size != scanned.size or now.st_mtime_ns != scanned.mtime_ns

    def _changed_during_read(self, scanned: ScannedFile, report: IndexReport) -> None:
        """The file changed while being read. Nothing is written for it; its
        record keeps the old size and mtime, so the next run sees the change."""
        report.failed += 1
        report.issues.append(
            FileIssue(
                scanned.path,
                ISSUE_CHANGED_DURING_READ,
                "the file changed while it was being read; it will be retried next run",
            )
        )

    # --- after all files ---------------------------------------------------------

    def _remove_vanished(
        self,
        collection_id: int,
        scan: ScanResult,
        existing: dict[str, FileRecord],
        report: IndexReport,
    ) -> None:
        """Step 5: delete records of files that are gone.

        Records under unreadable paths are kept. If the root became unavailable
        during the run, nothing is deleted.
        """
        seen = {f.path for f in scan.files}
        vanished = sorted(
            path for path in existing if path not in seen and not scan.is_protected(path)
        )
        if not vanished:
            return
        if not root_available(scan.root):
            report.complete = False
            report.issues.append(
                FileIssue(
                    ".",
                    ISSUE_ROOT_UNAVAILABLE,
                    "the root became unavailable during the run; no file records were removed",
                )
            )
            return
        report.removed += self.store.repository.delete_files(collection_id, vanished)

    def _count_duplicates(self, collection_id: int) -> int:
        """Files whose content is identical to an earlier file (by path)."""
        linked: dict[int, int] = {}
        for record in self.store.repository.list_files(collection_id):
            if record.document_id is not None:
                linked[record.document_id] = linked.get(record.document_id, 0) + 1
        return sum(count - 1 for count in linked.values())


def _notify(callback: ProgressCallback | None, report: IndexReport) -> None:
    if callback is not None:
        callback(replace(report, issues=list(report.issues)))


def index_collection(
    db_path: str | os.PathLike[str],
    collection_id: int,
    registry: ParserRegistry,
    analyzer: Analyzer,
    *,
    full: bool = False,
    on_progress: ProgressCallback | None = None,
) -> IndexReport:
    """Open a store at ``db_path``, run one indexing pass, close the store."""
    with IndexStore.open(db_path) as store:
        return Indexer(store, registry, analyzer).run(
            collection_id, full=full, on_progress=on_progress
        )
