"""JobManager: background jobs, one at a time, each with its own connection."""

import threading
from pathlib import Path

import pytest

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore, NotFoundError
from slidefind.indexing import JobConflictError, JobManager, JobStatus
from slidefind.models import ParsedDocument
from slidefind.parsing import ParserRegistry, PdfParser, PptxParser, default_registry
from tests.integration.indexing_support import pdf, searchable

TIMEOUT = 60


class GatedRegistry(ParserRegistry):
    """Parses normally, but waits for ``gate`` before each parse."""

    def __init__(self, gate: threading.Event, reached: threading.Event) -> None:
        super().__init__([PdfParser(), PptxParser()])
        self.gate = gate
        self.reached = reached
        self.threads: set[str] = set()

    def parse(self, path: Path) -> ParsedDocument:
        self.threads.add(threading.current_thread().name)
        self.reached.set()
        assert self.gate.wait(TIMEOUT)
        return super().parse(path)


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, Path, int]:
    root = tmp_path / "library"
    pdf(root / "a.pdf", "alpha text")
    pdf(root / "b.pdf", "beta text")
    (root / "bad.pdf").write_bytes(b"not a pdf")
    db = tmp_path / "index.db"
    with IndexStore.open(db) as store:
        collection = store.repository.add_collection(str(root)).id
    return root, db, collection


def test_job_runs_in_the_background_and_reports_final_statistics(
    setup: tuple[Path, Path, int],
) -> None:
    root, db, collection = setup
    jobs = JobManager(db, default_registry, TextAnalyzer)

    started = jobs.start(collection)
    assert (started.state, started.id, started.collection_id) == ("pending", 1, collection)
    final = jobs.wait(started.id, TIMEOUT)

    assert final.state == "completed" and final.finished
    assert (final.total, final.done, final.skipped, final.failed) == (3, 3, 0, 1)
    assert (final.indexed, final.relinked, final.removed, final.unsupported) == (2, 0, 0, 0)
    assert len(final.errors) == 1 and final.errors[0].startswith("bad.pdf: ")
    assert final.current is None and final.finished_at is not None
    assert jobs.active() is None
    with IndexStore.open(db) as store:
        assert searchable(store, collection, "alpha") == {("a.pdf", 1)}

    second = jobs.wait(jobs.start(collection).id, TIMEOUT)
    assert (second.state, second.total, second.skipped, second.failed, second.indexed) == (
        "completed", 3, 2, 1, 0
    )
    assert second.id == 2


def test_only_one_job_at_a_time_and_progress_is_visible(setup: tuple[Path, Path, int]) -> None:
    _, db, collection = setup
    gate, reached = threading.Event(), threading.Event()
    registry = GatedRegistry(gate, reached)
    jobs = JobManager(db, lambda: registry, TextAnalyzer)

    job = jobs.start(collection)
    try:
        assert reached.wait(TIMEOUT)
        running = jobs.get(job.id)
        assert running.state == "running"
        assert (running.total, running.done) == (3, 0)
        assert running.current == "a.pdf"
        assert jobs.active() == running
        with pytest.raises(JobConflictError, match="already running"):
            jobs.start(collection)
    finally:
        gate.set()
    final = jobs.wait(job.id, TIMEOUT)
    assert final.state == "completed" and final.done == 3
    # The work ran in the job's own thread, with its own SQLite connection.
    assert registry.threads == {f"slidefind-index-{job.id}"}
    assert jobs.wait(jobs.start(collection).id, TIMEOUT).state == "completed"


def test_unavailable_root_fails_the_job_and_keeps_the_index(
    setup: tuple[Path, Path, int],
) -> None:
    root, db, collection = setup
    jobs = JobManager(db, default_registry, TextAnalyzer)
    assert jobs.wait(jobs.start(collection).id, TIMEOUT).state == "completed"

    root.rename(root.with_name("moved"))
    failed = jobs.wait(jobs.start(collection).id, TIMEOUT)

    assert failed.state == "failed"
    assert any("RootUnavailableError" in line for line in failed.errors)
    assert jobs.active() is None
    with IndexStore.open(db) as store:
        assert len(store.repository.list_files(collection)) == 3
        assert searchable(store, collection, "alpha") == {("a.pdf", 1)}


def test_unknown_collection_job_and_memory_database(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    jobs = JobManager(db, default_registry, TextAnalyzer)
    with pytest.raises(NotFoundError):
        jobs.start(42)
    assert jobs.active() is None
    with pytest.raises(KeyError):
        jobs.get(1)
    with pytest.raises(ValueError, match="database file"):
        JobManager(":memory:", default_registry, TextAnalyzer)


def test_status_snapshots_are_immutable(setup: tuple[Path, Path, int]) -> None:
    _, db, collection = setup
    jobs = JobManager(db, default_registry, TextAnalyzer)
    final = jobs.wait(jobs.start(collection).id, TIMEOUT)
    assert isinstance(final, JobStatus)
    with pytest.raises(AttributeError):
        final.state = "running"  # type: ignore[misc]
