"""The JSON, CSV and Markdown reports, written from a real (quick) run."""

import csv
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from benchmarks.dataset import load_dataset
from benchmarks.report import FILES, markdown, metric_names, write_reports
from benchmarks.runner import run_benchmark


@pytest.fixture(scope="module")
def report(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    dataset = load_dataset()
    settings = replace(
        dataset.run,
        iterations=1,
        warmup=0,
        warm_passes=1,
        scale=(1,),
        memory=False,
        methods=("bm25f", "overlap"),
    )
    return run_benchmark(dataset, settings, temp_parent=tmp_path_factory.mktemp("bench"))


@pytest.fixture(scope="module")
def written(report: dict[str, Any], tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("out")
    paths = write_reports(report, out)
    assert [p.name for p in paths] == list(FILES)
    return out


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_the_json_report_is_complete_and_round_trips(report: dict[str, Any], written: Path) -> None:
    data = json.loads((written / "report.json").read_text(encoding="utf-8"))
    assert data == json.loads(json.dumps(report))
    assert set(data) == {
        "schema_version",
        "environment",
        "config",
        "dataset",
        "indexing_check",
        "quality",
        "performance",
        "warnings",
        "limitations",
    }
    env = data["environment"]
    assert {"timestamp_utc", "python", "platform", "dependencies", "git"} <= set(env)
    assert env["dependencies"]["slidefind"] == "0.1.0"
    assert data["dataset"]["corpus_sha256"] == load_dataset().manifest.corpus_sha256
    assert data["config"]["settings"]["methods"] == ["bm25f", "overlap"]
    assert data["limitations"] and data["warnings"] == []


def test_query_metrics_csv_has_one_row_per_method_and_query(
    report: dict[str, Any], written: Path
) -> None:
    rows = read_csv(written / "query_metrics.csv")
    assert len(rows) == 2 * 49
    names = metric_names(report)
    assert list(rows[0])[:8] == [
        "method",
        "query_id",
        "split",
        "text",
        "type",
        "features",
        "answerable",
        "total",
    ]
    assert all(name in rows[0] for name in names)
    by_key = {(r["method"], r["query_id"]): r for r in rows}
    for method, data in report["quality"]["methods"].items():
        for q in data["queries"]:
            row = by_key[(method, q["query_id"])]
            assert row["text"] == q["text"]
            assert row["retrieved"] == "|".join(r["unit"] for r in q["results"])
            assert row["grades"] == "|".join(str(r["grade"]) for r in q["results"])
            for name in names:
                value = q["metrics"][name]
                assert row[name] == ("" if value is None else repr(value))
    phrase = by_key[("bm25f", "q04")]
    assert phrase["text"] == '"priority queue"'  # quotes survive CSV quoting
    assert by_key[("bm25f", "q47")]["type"] == "pptx"
    assert by_key[("bm25f", "q05")]["recall@10"] == ""  # undefined, not 0


def test_latency_and_performance_csvs(report: dict[str, Any], written: Path) -> None:
    latency = read_csv(written / "query_latency.csv")
    assert [r["query_id"] for r in latency] == [q.query_id for q in load_dataset().queries]
    assert all(float(r["cold_ms"]) >= 0 and r["warm_samples"] == "1" for r in latency)
    performance = read_csv(written / "performance.csv")
    keys = {(r["section"], r["measurement"]) for r in performance}
    for expected in [
        ("indexing", "full_index_median"),
        ("indexing", "no_change_index_median"),
        ("indexing", "units_indexed"),
        ("indexing", "units_per_second"),
        ("indexing", "files_discovered"),
        ("indexing", "files_failed"),
        ("query_latency", "cold_median"),
        ("query_latency", "warm_p95"),
        ("scaling_1", "full_index_median"),
        ("scaling_1", "query_warm_median"),
    ]:
        assert expected in keys, expected
    units = next(
        r for r in performance if r["measurement"] == "units_indexed" and r["section"] == "indexing"
    )
    assert (units["value"], units["unit"]) == ("36", "units")


def test_the_markdown_report_has_every_section(report: dict[str, Any], written: Path) -> None:
    text = (written / "report.md").read_text(encoding="utf-8")
    assert text == markdown(report)
    for heading in (
        "# SlideFind benchmark report",
        "## Overview",
        "## Dataset",
        "## Method",
        "## Search quality",
        "### Aggregates (answerable queries)",
        "### By feature (BM25F)",
        "### Unanswerable queries (BM25F)",
        "### Per query (BM25F)",
        "### Weakest answerable queries",
        "## Performance",
        "### Indexing the corpus",
        "### Query latency",
        "### Scaling",
        "## Limitations",
    ):
        assert heading in text, heading
    overall = report["quality"]["methods"]["bm25f"]["summary"]["overall"]["metrics"]
    for value in overall.values():
        assert f"{value:.4f}" in text  # the numbers are the computed ones
    for q in report["quality"]["methods"]["bm25f"]["queries"]:
        assert f"| {q['query_id']} |" in text  # every query appears, weak ones included
    assert report["dataset"]["corpus_sha256"] in text


def test_markdown_shows_errors_and_warnings(report: dict[str, Any]) -> None:
    import copy

    broken = copy.deepcopy(report)
    q07 = next(
        q for q in broken["quality"]["methods"]["bm25f"]["queries"] if q["query_id"] == "q07"
    )
    q07["error"] = "RuntimeError: boom"
    broken["warnings"] = ["bm25f: 1 queries failed: q07"]
    broken["indexing_check"]["manifest_mismatches"] = [
        "web/x.pdf: 2 units indexed, manifest says 3"
    ]
    text = markdown(broken)
    assert "ERROR: RuntimeError: boom" in text
    assert "## Warnings\n\n- bm25f: 1 queries failed: q07" in text
    assert "**The index does not match the manifest:**" in text
    assert "- web/x.pdf: 2 units indexed, manifest says 3" in text
