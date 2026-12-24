"""The benchmark run end to end, on the real parsers, index and search.

Expected rankings below follow from the corpus text and the documented
SlideFind behaviour (stem space for bare words, exact space and adjacency for
phrases). They check the benchmark and the engine together; they never feed
back into the judgments in benchmarks/qrels.csv.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from benchmarks import runner
from benchmarks.compare import describe, quality_differences, quality_fingerprint
from benchmarks.dataset import Dataset, load_dataset
from slidefind.search import SearchService

QUICK = {"iterations": 1, "warmup": 0, "warm_passes": 1, "scale": (2,), "memory": True}


def quick_run(dataset: Dataset, temp_parent: Path, **overrides: Any) -> dict[str, Any]:
    settings = replace(dataset.run, **{**QUICK, **overrides})
    return runner.run_benchmark(dataset, settings, temp_parent=temp_parent)


@pytest.fixture(scope="module")
def dataset() -> Dataset:
    return load_dataset()


@pytest.fixture(scope="module")
def report(dataset: Dataset, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return quick_run(dataset, tmp_path_factory.mktemp("run"))


def bm25f(report: dict[str, Any], query_id: str) -> dict[str, Any]:
    queries: list[dict[str, Any]] = report["quality"]["methods"]["bm25f"]["queries"]
    return next(q for q in queries if q["query_id"] == query_id)


def units(report: dict[str, Any], query_id: str) -> list[str]:
    return [r["unit"] for r in bm25f(report, query_id)["results"]]


# --- indexing the real corpus ----------------------------------------------------------------


def test_the_corpus_indexes_as_the_manifest_says(report: dict[str, Any]) -> None:
    check = report["indexing_check"]
    assert check["manifest_mismatches"] == []
    assert (check["discovered"], check["indexed"], check["failed"], check["units"]) == (
        12,
        11,
        1,
        36,
    )
    assert [(i["path"], i["kind"]) for i in check["issues"]] == [
        ("misc/broken-slides.pptx", "parse_error")
    ]
    assert report["warnings"] == []


# --- search behaviour through the benchmark ---------------------------------------------------


def test_stem_space_makes_inflections_equivalent(report: dict[str, Any]) -> None:
    for a, b in (("q01", "q02"), ("q11", "q12"), ("q20", "q21")):
        assert units(report, a) == units(report, b), (a, b)
        assert bm25f(report, a)["metrics"] == bm25f(report, b)["metrics"]


def test_phrases_use_the_exact_space(report: dict[str, Any]) -> None:
    # The corpus writes "shortest paths"; the singular phrase only matches the
    # phrase-query example on the search-engine slide, which is judged 0.
    assert units(report, "q09") and all(
        u.startswith("algorithms/graph-algorithms.pptx#") for u in units(report, "q09")
    )
    assert units(report, "q10") == ["misc/search-engine-overview.pptx#3"]
    assert bm25f(report, "q10")["metrics"]["recall@10"] == 0.0
    # Bare words match both by stem.
    assert {"algorithms/graph-algorithms.pptx#4", "algorithms/graph-algorithms.pptx#2"} <= set(
        units(report, "q08")
    )


def test_phrase_word_order_matters(report: dict[str, Any]) -> None:
    for query_id in ("q05", "q14"):
        assert bm25f(report, query_id)["total"] == 0
    assert bm25f(report, "q04")["total"] > 0
    na = report["quality"]["methods"]["bm25f"]["summary"]["no_answer"]
    assert na["queries"] == 5
    # Only the stop-word query returns anything: B6 searches stop words when nothing else is left.
    assert na["returned_results"] == [{"query_id": "q46", "total": bm25f(report, "q46")["total"]}]
    assert bm25f(report, "q46")["total"] > 0


def test_technical_tokens(report: dict[str, Any]) -> None:
    assert set(units(report, "q17")) == {
        f"programming/cpp-templates-and-stl.pdf#{n}" for n in (1, 2, 3)
    } | {f"programming/memory-management.pptx#{n}" for n in (1, 2, 3)}
    assert units(report, "q18") == ["programming/cpp-templates-and-stl.pdf#3"]  # C# is not C
    assert units(report, "q26") == units(report, "q27") == ["web/http-fundamentals.pdf#3"]
    assert units(report, "q32")[0] == "databases/indexing-and-b-trees.pdf#2"


def test_title_body_and_speaker_note_matches(report: dict[str, Any]) -> None:
    assert units(report, "q40") == ["algorithms/graph-algorithms.pptx#2"]  # only in the notes
    assert units(report, "q41") == ["misc/search-engine-overview.pptx#2"]  # only in the notes
    assert units(report, "q37") == ["programming/memory-management.pptx#2"]  # title and body
    assert units(report, "q16") == ["algorithms/graph-algorithms.pptx#2"]  # body


def test_the_type_filter(report: dict[str, Any]) -> None:
    assert all(".pptx#" in u for u in units(report, "q47"))
    assert any(".pdf#" in u for u in units(report, "q03"))


def test_metrics_follow_the_rankings_and_grades(report: dict[str, Any], dataset: Dataset) -> None:
    for data in report["quality"]["methods"].values():
        for q in data["queries"]:
            grades = dataset.grades(q["query_id"])
            for r in q["results"]:
                assert r["grade"] == grades.get(r["unit"], 0)
                assert r["judged"] == (r["unit"] in grades)
            assert len(q["results"]) <= report["config"]["depth"]
            if not q["answerable"]:
                assert q["metrics"]["recall@10"] is None and q["metrics"]["ndcg@10"] is None
    q07 = bm25f(report, "q07")
    assert q07["results"][0] == {
        **q07["results"][0],
        "unit": "algorithms/graph-algorithms.pptx#4",
        "grade": 2,
    }
    assert q07["metrics"]["reciprocal_rank"] == 1.0
    assert q07["metrics"]["precision@5"] == 0.2


def test_aggregates_are_macro_averages_over_answerable_queries(report: dict[str, Any]) -> None:
    data = report["quality"]["methods"]["bm25f"]
    answerable = [q for q in data["queries"] if q["answerable"]]
    overall = data["summary"]["overall"]
    assert overall["queries"] == len(answerable) == 44
    for name, value in overall["metrics"].items():
        assert value == pytest.approx(sum(q["metrics"][name] for q in answerable) / len(answerable))
    splits = data["summary"]["by_split"]
    assert splits["dev"]["queries"] + splits["test"]["queries"] == 44
    assert set(report["quality"]["methods"]) == {"bm25f", "bm25", "tfidf", "overlap"}


# --- performance (shape only; never thresholds) -------------------------------------------------


def test_performance_sections_have_samples_not_thresholds(report: dict[str, Any]) -> None:
    perf = report["performance"]
    assert perf["indexing"]["measured_runs"] == 1 and perf["indexing"]["full"]["samples"] == 1
    assert perf["indexing"]["full"]["median_ms"] > 0
    assert perf["indexing"]["units"] == 36
    assert perf["indexing"]["index_bytes"]["total"] > 0
    latency = perf["query_latency"]
    assert latency["cold"]["samples"] == latency["warm"]["samples"] == 49
    assert len(latency["per_query"]) == 49
    assert perf["memory"]["peak_python_bytes"] > 0
    (step,) = perf["scaling"]
    assert (step["synthetic_documents"], step["files"], step["units"]) == (2, 14, 42)


# --- repeatability ------------------------------------------------------------------------------


def test_a_second_run_gives_identical_quality(
    report: dict[str, Any], dataset: Dataset, tmp_path: Path
) -> None:
    again = quick_run(dataset, tmp_path, scale=(), memory=False)
    assert quality_differences(report, again) == []
    assert quality_fingerprint(report) == quality_fingerprint(again)
    identical, lines = describe(report, again)
    assert identical and "Quality identical: same rankings, grades and metrics." in lines
    # Timings are measured again, so they are not expected to be equal.
    assert again["performance"]["indexing"]["full"]["samples"] == 1


def test_a_changed_ranking_is_reported_as_a_difference(report: dict[str, Any]) -> None:
    import copy

    changed = copy.deepcopy(report)
    changed["quality"]["methods"]["bm25f"]["queries"][0]["results"].reverse()
    differences = quality_differences(report, changed)
    assert differences and all(
        d.startswith(".quality.methods.bm25f.queries[0].results") for d in differences
    )


# --- failures and clean-up ----------------------------------------------------------------------


def test_a_failing_query_scores_zero_and_is_reported(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = SearchService.search

    def flaky(self: SearchService, collection_id: int, query: str, **kwargs: Any) -> Any:
        if query == "dijkstra":
            raise RuntimeError("simulated search failure")
        return original(self, collection_id, query, **kwargs)

    monkeypatch.setattr(SearchService, "search", flaky)
    result = quick_run(dataset, tmp_path, scale=(), memory=False, methods=("bm25f",))
    q07 = bm25f(result, "q07")
    assert q07["error"] == "RuntimeError: simulated search failure"
    assert q07["results"] == [] and q07["metrics"]["ndcg@10"] == 0.0
    overall = result["quality"]["methods"]["bm25f"]["summary"]["overall"]
    assert (overall["queries"], overall["failed"]) == (44, 1)  # still in the average
    assert result["warnings"] == [
        "bm25f: 1 queries failed: q07",
        "query latency: 1 queries failed and were not timed: q07",
    ]
    latency = result["performance"]["query_latency"]
    assert latency["failed"] == ["q07"]
    assert latency["warm"]["samples"] == 48
    q07_latency = next(q for q in latency["per_query"] if q["query_id"] == "q07")
    assert q07_latency == {
        "query_id": "q07",
        "cold_ms": None,
        "warm_median_ms": None,
        "warm_samples": 0,
        "error": "RuntimeError: simulated search failure",
    }


def test_the_run_needs_no_network(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    attempts: list[object] = []

    def refuse(*args: object, **kwargs: object) -> None:
        attempts.append(args)
        raise OSError("network disabled for this test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    result = quick_run(dataset, tmp_path, scale=(1,), memory=False, methods=("bm25f",))
    assert result["warnings"] == []
    assert attempts == []


def test_the_temporary_directory_is_removed(dataset: Dataset, tmp_path: Path) -> None:
    quick_run(dataset, tmp_path, scale=(), memory=False, methods=("bm25f",))
    assert list(tmp_path.iterdir()) == []


def test_the_temporary_directory_is_removed_after_an_error(
    dataset: Dataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(runner, "measure_indexing", broken)
    with pytest.raises(OSError, match="simulated"):
        quick_run(dataset, tmp_path, scale=(), memory=False, methods=("bm25f",))
    assert list(tmp_path.iterdir()) == []


def test_the_corpus_folder_is_not_modified(report: dict[str, Any], dataset: Dataset) -> None:
    assert load_dataset().manifest.corpus_sha256 == dataset.manifest.corpus_sha256
    assert sorted(
        p.relative_to(dataset.root).as_posix() for p in dataset.root.rglob("*") if p.is_file()
    ) == sorted(f.path for f in dataset.manifest.files)
