"""Background indexing jobs: one at a time, each on its own SQLite connection.

Jobs live in memory only (the schema has no jobs table): they are lost when
the process exits, and the index itself is left consistent either way.
"""

import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal

from slidefind.index import IndexStore
from slidefind.models import Analyzer
from slidefind.parsing import ParserRegistry

from .pipeline import Indexer, IndexReport
from .scanner import FileIssue, IndexingError

JobState = Literal["pending", "running", "completed", "failed"]
FINISHED_STATES: frozenset[str] = frozenset({"completed", "failed"})
MAX_ERRORS = 1000


class JobConflictError(IndexingError):
    """Another indexing job is already pending or running."""


@dataclass(frozen=True)
class JobStatus:
    """Snapshot of a job. The first seven fields match the API's JobResponse."""

    id: int
    state: JobState
    total: int  # supported files found by the scan (0 until the scan finishes)
    done: int  # supported files handled so far, whatever the outcome
    skipped: int  # unchanged files that were not read
    failed: int
    errors: tuple[str, ...]  # "path: message", at most MAX_ERRORS
    collection_id: int
    full: bool
    indexed: int = 0
    relinked: int = 0
    duplicates: int = 0
    unsupported: int = 0
    removed: int = 0
    documents_deleted: int = 0
    complete: bool = True
    current: str | None = None
    issues: tuple[FileIssue, ...] = ()
    created_at: str = ""
    finished_at: str | None = None

    @property
    def finished(self) -> bool:
        return self.state in FINISHED_STATES


ERROR_KINDS = frozenset(
    {
        "parse_error",
        "read_error",
        "changed_during_read",
        "storage_error",
        "still_failing",
        "unreadable_file",
        "unreadable_directory",
        "root_unavailable",
        "symlink_escape",
        "broken_symlink",
    }
)


def errors_from(issues: tuple[FileIssue, ...] | list[FileIssue]) -> tuple[str, ...]:
    """User-facing error lines. Parser warnings and skipped directory links are
    kept in ``issues`` but are not errors."""
    lines = [f"{i.path}: {i.message}" for i in issues if i.kind in ERROR_KINDS]
    return tuple(lines[:MAX_ERRORS])


@dataclass
class _Job:
    status: JobStatus
    thread: threading.Thread | None = None
    finished: threading.Event = field(default_factory=threading.Event)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class JobManager:
    """Starts indexing jobs in a background thread, one at a time.

    The worker thread opens its own IndexStore on ``db_path`` (SQLite
    connections cannot cross threads), so ``db_path`` must be a file, not
    ":memory:". ``registry_factory`` and ``analyzer_factory`` are called in the
    worker thread.
    """

    def __init__(
        self,
        db_path: str | os.PathLike[str],
        registry_factory: Callable[[], ParserRegistry],
        analyzer_factory: Callable[[], Analyzer],
    ) -> None:
        if str(db_path) == ":memory:":
            raise ValueError("JobManager needs a database file; ':memory:' is per connection")
        self.db_path = db_path
        self.registry_factory = registry_factory
        self.analyzer_factory = analyzer_factory
        self._lock = threading.Lock()
        self._jobs: dict[int, _Job] = {}
        self._next_id = 1
        self._active: int | None = None

    def start(self, collection_id: int, *, full: bool = False) -> JobStatus:
        """Start indexing ``collection_id`` and return its pending status.

        Raises NotFoundError (from slidefind.index) for an unknown collection
        and JobConflictError if a job is already pending or running.
        """
        with IndexStore.open(self.db_path) as store:
            store.repository.get_collection(collection_id)  # NotFoundError if unknown
        with self._lock:
            if self._active is not None:
                raise JobConflictError(f"indexing job {self._active} is already running")
            job_id = self._next_id
            self._next_id += 1
            status = JobStatus(
                id=job_id,
                state="pending",
                total=0,
                done=0,
                skipped=0,
                failed=0,
                errors=(),
                collection_id=collection_id,
                full=full,
                created_at=_now(),
            )
            job = _Job(status)
            self._jobs[job_id] = job
            self._active = job_id
            job.thread = threading.Thread(
                target=self._work, args=(job_id,), name=f"slidefind-index-{job_id}", daemon=True
            )
            job.thread.start()
            return status

    def get(self, job_id: int) -> JobStatus:
        """Current snapshot. Raises KeyError for an unknown job id."""
        with self._lock:
            return self._jobs[job_id].status

    def active(self) -> JobStatus | None:
        with self._lock:
            return None if self._active is None else self._jobs[self._active].status

    def wait(self, job_id: int, timeout: float | None = None) -> JobStatus:
        """Block until the job finishes (or ``timeout`` seconds pass)."""
        with self._lock:
            job = self._jobs[job_id]
        job.finished.wait(timeout)
        return self.get(job_id)

    # --- worker thread ------------------------------------------------------------

    def _work(self, job_id: int) -> None:
        try:
            self._update(job_id, state="running")
            with IndexStore.open(self.db_path) as store:
                indexer = Indexer(store, self.registry_factory(), self.analyzer_factory())
                status = self.get(job_id)
                report = indexer.run(
                    status.collection_id,
                    full=status.full,
                    on_progress=lambda progress: self._progress(job_id, progress),
                )
            self._progress(job_id, report, state="completed")
        except Exception as exc:  # the job fails; the index keeps its last good state
            message = f"indexing failed: {type(exc).__name__}: {exc}"
            with self._lock:
                current = self._jobs[job_id].status
                errors = (current.errors + (f".: {message}",))[:MAX_ERRORS]
            self._update(job_id, state="failed", errors=errors, current=None)
        finally:
            with self._lock:
                job = self._jobs[job_id]
                job.status = replace(job.status, finished_at=_now())
                if self._active == job_id:
                    self._active = None
                job.finished.set()

    def _progress(self, job_id: int, report: IndexReport, state: JobState | None = None) -> None:
        changes: dict[str, object] = {
            "total": report.discovered,
            "done": report.processed,
            "skipped": report.unchanged,
            "failed": report.failed,
            "indexed": report.indexed,
            "relinked": report.relinked,
            "duplicates": report.duplicates,
            "unsupported": report.unsupported,
            "removed": report.removed,
            "documents_deleted": report.documents_deleted,
            "complete": report.complete,
            "current": report.current,
            "issues": tuple(report.issues),
            "errors": errors_from(report.issues),
        }
        if state is not None:
            changes["state"] = state
        self._update(job_id, **changes)

    def _update(self, job_id: int, **changes: object) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status = replace(job.status, **changes)  # type: ignore[arg-type]
