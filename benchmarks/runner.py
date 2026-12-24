"""The benchmark run: index the corpus with SlideFind, evaluate, measure.

Everything happens in one temporary directory that is removed afterwards,
also on errors. The corpus folder is only read, and no existing database is
opened. Phases, in order:

1. **Quality**: index the corpus once, check the result against the manifest,
   then run every query with every method. No timing is involved, so this
   part is deterministic for a given corpus, dataset and SlideFind version.
2. **Indexing performance**: ``warmup`` untimed runs, then ``iterations``
   timed runs, each on a fresh database: a full index, then a no-change
   re-index. Opening the database and registering the folder are not timed.
3. **Memory** (optional): one more full index under ``tracemalloc``, kept out
   of the timed runs because tracing slows Python down.
4. **Query latency** (BM25F, the production path): a cold pass (each query
   once, on a newly opened connection) and ``warm_passes`` timed passes.
5. **Scaling**: for each size, the corpus plus that many synthetic documents,
   generated before timing starts, then indexing and warm query latency.
"""

import shutil
import tempfile
import tracemalloc
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import Any

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore
from slidefind.indexing import Indexer, IndexReport, resolve_root
from slidefind.parsing import default_registry
from slidefind.ranking import BM25F

from . import corpus, evaluate, perf
from .dataset import Dataset, RunSettings
from .env import environment
from .methods import LABELS, search_service

REPORT_SCHEMA = 1
REPO_ROOT = Path(__file__).resolve().parents[1]

Progress = Callable[[str], None]


@dataclass(frozen=True)
class Indexed:
    store: IndexStore
    collection_id: int
    report: IndexReport


def _index(db_path: Path, root: Path) -> Indexed:
    store = IndexStore.open(db_path)
    collection = store.repository.add_collection(str(resolve_root(root)))
    report = Indexer(store, default_registry(), TextAnalyzer()).run(collection.id)
    return Indexed(store, collection.id, report)


def _report_counts(report: IndexReport) -> dict[str, int]:
    return {
        "discovered": report.discovered,
        "indexed": report.indexed,
        "relinked": report.relinked,
        "unchanged": report.unchanged,
        "failed": report.failed,
        "unsupported": report.unsupported,
    }


def check_indexing(indexed: Indexed, dataset: Dataset) -> dict[str, Any]:
    """Compare what SlideFind indexed with what the manifest expects."""
    repository = indexed.store.repository
    files = {f.path: f for f in repository.list_files(indexed.collection_id)}
    problems: list[str] = []
    for expected in dataset.manifest.files:
        record = files.get(expected.path)
        if record is None:
            problems.append(f"{expected.path}: not seen by the indexer")
            continue
        if expected.expect == "failed":
            if record.status != "error":
                problems.append(f"{expected.path}: expected to fail, status {record.status}")
            continue
        if record.status != "indexed" or record.document_id is None:
            problems.append(
                f"{expected.path}: expected to index, status {record.status}: {record.error}"
            )
            continue
        units = repository.count_units(record.document_id)
        if units != expected.units:
            problems.append(
                f"{expected.path}: {units} units indexed, manifest says {expected.units}"
            )
    return {
        **_report_counts(indexed.report),
        "units": indexed.store.reader.stats(indexed.collection_id).unit_count,
        "issues": [
            {"path": i.path, "kind": i.kind, "message": i.message} for i in indexed.report.issues
        ],
        "manifest_mismatches": problems,
    }


def measure_queries(indexed: Indexed, dataset: Dataset, passes: int, cold: bool) -> dict[str, Any]:
    """Latency of every query through SearchService with BM25F (the production ranker)."""
    service = search_service(indexed.store, TextAnalyzer(), BM25F())  # production ranker
    depth = dataset.cutoffs.depth

    def run(query_text: str, file_type: str | None) -> Callable[[], object]:
        return lambda: service.search(
            indexed.collection_id, query_text, file_type=file_type, limit=depth
        )

    errors: dict[str, str] = {}

    def sample(query_id: str, operation: Callable[[], object]) -> int | None:
        """Elapsed ns, or None if the query raised (recorded, not timed)."""
        if query_id in errors:
            return None
        try:
            _, elapsed = perf.timed(operation)
        except Exception as exc:
            errors[query_id] = f"{type(exc).__name__}: {exc}"
            return None
        return elapsed

    cold_ns: dict[str, int] = {}
    for query in dataset.queries:
        elapsed = sample(query.query_id, run(query.text, query.file_type))
        if cold and elapsed is not None:  # without `cold`, this pass is an untimed warm-up
            cold_ns[query.query_id] = elapsed
    warm_ns: dict[str, list[int]] = {q.query_id: [] for q in dataset.queries}
    for _ in range(passes):
        for query in dataset.queries:
            elapsed = sample(query.query_id, run(query.text, query.file_type))
            if elapsed is not None:
                warm_ns[query.query_id].append(elapsed)
    all_warm = [d for samples in warm_ns.values() for d in samples]
    if not all_warm:
        raise RuntimeError(f"every query failed during the latency measurement: {errors}")
    result: dict[str, Any] = {
        "ranker": "bm25f",
        "queries": len(dataset.queries),
        "warm_passes": passes,
        "failed": sorted(errors),
        "warm": perf.summarize(all_warm).as_dict(),
        "per_query": [
            {
                "query_id": q.query_id,
                "cold_ms": cold_ns[q.query_id] / 1e6 if q.query_id in cold_ns else None,
                "warm_median_ms": perf.summarize(warm_ns[q.query_id]).median_ms
                if warm_ns[q.query_id]
                else None,
                "warm_samples": len(warm_ns[q.query_id]),
                "error": errors.get(q.query_id),
            }
            for q in dataset.queries
        ],
    }
    if cold:
        result["cold"] = perf.summarize(list(cold_ns.values())).as_dict()
    return result


def measure_indexing(
    root: Path, workdir: Path, settings: RunSettings, label: str, progress: Progress
) -> dict[str, Any]:
    full_ns: list[int] = []
    unchanged_ns: list[int] = []
    counts: dict[str, int] = {}
    units = 0
    size: dict[str, int] = {}
    for run in range(settings.warmup + settings.iterations):
        measured = run >= settings.warmup
        db = workdir / f"{label}-{run}.db"
        store = IndexStore.open(db)  # setup: not timed
        try:
            collection = store.repository.add_collection(str(resolve_root(root)))
            index_once = partial(
                Indexer(store, default_registry(), TextAnalyzer()).run, collection.id
            )
            report, elapsed = perf.timed(index_once)
            again, elapsed_again = perf.timed(index_once)
            if measured:
                full_ns.append(elapsed)
                unchanged_ns.append(elapsed_again)
                counts = _report_counts(report)
                counts["unchanged_on_rerun"] = again.unchanged
                units = store.reader.stats(collection.id).unit_count
        finally:
            store.close()
        if measured and not size:
            size = perf.database_size(db)
        progress(
            f"  {label}: {'run' if measured else 'warm-up'} {run + 1} took {elapsed / 1e6:.1f} ms"
        )
    full = perf.summarize(full_ns)
    return {
        "warmup_runs": settings.warmup,
        "measured_runs": settings.iterations,
        "files": counts,
        "units": units,
        "full": full.as_dict(),
        "no_change": perf.summarize(unchanged_ns).as_dict(),
        "units_per_second": perf.per_second(units, int(full.median_ms * 1e6)),
        "files_per_second": perf.per_second(counts.get("discovered", 0), int(full.median_ms * 1e6)),
        "index_bytes": size,
    }


def measure_memory(root: Path, workdir: Path) -> dict[str, Any]:
    tracemalloc.start()
    try:
        indexed = _index(workdir / "memory.db", root)
        indexed.store.close()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {
        "peak_python_bytes": peak,
        "note": "tracemalloc: Python allocations only; "
        "SQLite and PDFium native memory are not included",
    }


def measure_scaling(
    dataset: Dataset, workdir: Path, settings: RunSettings, progress: Progress
) -> list[dict[str, Any]]:
    steps = []
    for extra in settings.scale:
        root = workdir / f"scale-{extra}" / "corpus"
        shutil.copytree(dataset.root, root)  # setup: not timed
        synthetic_units = corpus.write_synthetic(root, extra, settings.seed)
        progress(f"Scaling step: corpus + {extra} synthetic documents ({synthetic_units} units)")
        indexing = measure_indexing(
            root, workdir / f"scale-{extra}", settings, f"scale-{extra}", progress
        )
        indexed = _index(workdir / f"scale-{extra}" / "latency.db", root)
        try:
            latency = measure_queries(indexed, dataset, settings.warm_passes, cold=False)
        finally:
            indexed.store.close()
        steps.append(
            {
                "synthetic_documents": extra,
                "files": indexing["files"].get("discovered", 0),
                "units": indexing["units"],
                "indexing": indexing,
                "query_latency_warm": latency["warm"],
            }
        )
    return steps


def run_benchmark(
    dataset: Dataset,
    settings: RunSettings | None = None,
    progress: Progress = lambda message: None,
    temp_parent: Path | None = None,
) -> dict[str, Any]:
    """Run everything and return the report as plain data (JSON-ready)."""
    settings = settings or dataset.run
    with tempfile.TemporaryDirectory(prefix="slidefind-bench-", dir=temp_parent) as tmp:
        workdir = Path(tmp)
        db = workdir / "quality.db"
        progress(f"Indexing {dataset.manifest.unit_count} expected units from {dataset.root}")
        indexed = _index(db, dataset.root)
        try:
            check = check_indexing(indexed, dataset)
        finally:
            indexed.store.close()
        # A new connection, so the cold pass is the first use of this one.
        reopened = Indexed(IndexStore.open(db), indexed.collection_id, indexed.report)
        try:
            progress("Measuring query latency (cold pass, then warm passes)")
            latency = measure_queries(reopened, dataset, settings.warm_passes, cold=True)
            progress(
                f"Evaluating {len(dataset.queries)} queries with {', '.join(settings.methods)}"
            )
            outcomes = evaluate.evaluate(
                reopened.store, reopened.collection_id, dataset, TextAnalyzer(), settings.methods
            )
        finally:
            reopened.store.close()
        progress(
            f"Timing indexing: {settings.warmup} warm-up + {settings.iterations} measured runs"
        )
        indexing = measure_indexing(dataset.root, workdir, settings, "corpus", progress)
        memory = measure_memory(dataset.root, workdir) if settings.memory else None
        scaling = measure_scaling(dataset, workdir, settings, progress)
    return build_report(dataset, settings, check, outcomes, indexing, latency, memory, scaling)


def build_report(
    dataset: Dataset,
    settings: RunSettings,
    check: dict[str, Any],
    outcomes: dict[str, list[evaluate.QueryOutcome]],
    indexing: dict[str, Any],
    latency: dict[str, Any],
    memory: dict[str, Any] | None,
    scaling: list[dict[str, Any]],
) -> dict[str, Any]:
    files = dataset.manifest.files
    warnings = list(check["manifest_mismatches"])
    for method, results in outcomes.items():
        failed = [o.query.query_id for o in results if o.error]
        if failed:
            warnings.append(f"{method}: {len(failed)} queries failed: {', '.join(failed)}")
    if latency["failed"]:
        warnings.append(
            f"query latency: {len(latency['failed'])} queries failed and were not timed: "
            f"{', '.join(latency['failed'])}"
        )
    return {
        "schema_version": REPORT_SCHEMA,
        "environment": environment(REPO_ROOT),
        "config": {
            "dataset": dataset.name,
            "config_file": dataset.config_path.name,
            "judgments": dataset.judgment_mode,
            "cutoffs": asdict(dataset.cutoffs),
            "depth": dataset.cutoffs.depth,
            "settings": {
                **asdict(settings),
                "scale": list(settings.scale),
                "methods": list(settings.methods),
            },
        },
        "dataset": {
            "name": dataset.name,
            "licence": dataset.manifest.licence,
            "corpus_sha256": dataset.manifest.corpus_sha256,
            "files": len(files),
            "pdf_files": sum(1 for f in files if f.file_type == "pdf"),
            "pptx_files": sum(1 for f in files if f.file_type == "pptx"),
            "files_expected_to_fail": sum(1 for f in files if f.expect == "failed"),
            "units": dataset.manifest.unit_count,
            "pdf_pages": sum(f.units or 0 for f in files if f.file_type == "pdf"),
            "pptx_slides": sum(f.units or 0 for f in files if f.file_type == "pptx"),
            "queries": len(dataset.queries),
            "answerable_queries": sum(1 for q in dataset.queries if q.answerable),
            "queries_by_split": {
                s: sum(1 for q in dataset.queries if q.split == s) for s in ("dev", "test")
            },
            "judgments": len(dataset.judgments),
            "relevant_judgments": sum(1 for j in dataset.judgments if j.grade > 0),
        },
        "indexing_check": check,
        "quality": {
            "primary_method": "bm25f",
            "methods": {
                method: {
                    "label": LABELS[method],
                    "summary": evaluate.summarize(results, dataset),
                    "queries": [o.as_dict() for o in results],
                }
                for method, results in outcomes.items()
            },
        },
        "performance": {
            "clock": "time.perf_counter_ns (monotonic)",
            "indexing": indexing,
            "memory": memory,
            "query_latency": latency,
            "scaling": scaling,
        },
        "warnings": warnings,
        "limitations": limitations(dataset),
    }


def limitations(dataset: Dataset) -> list[str]:
    indexed = sum(1 for f in dataset.manifest.files if f.expect == "indexed")
    return [
        f"The corpus is small ({indexed} documents, {dataset.manifest.unit_count} units) "
        "and synthetic; absolute scores do not predict quality on real lecture material.",
        *LIMITATIONS,
    ]


LIMITATIONS = [
    "The judgments were written by the corpus author from each query's written need; "
    "they have not been reviewed by a second assessor.",
    "BM25F parameters were not tuned on the dev split; dev and test are reported "
    "separately for later tuning.",
    "Unanswerable queries are excluded from the quality averages and reported separately, "
    "as docs/SPEC.md requires.",
    "Cold latency is the first run of each query on a new connection; the operating "
    "system's file cache and Python's stemmer cache may already be warm from indexing.",
    "Scaling adds generated filler documents; their word distribution is artificial and "
    "they are never judged.",
    "Peak memory counts Python allocations only (tracemalloc).",
    "Timings depend on the machine and its load; compare runs from the same machine.",
]
