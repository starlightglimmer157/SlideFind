"""``python -m benchmarks`` as a developer runs it, in a fresh process.

The subprocesses get no network-related setup at all: the benchmark only
reads the repository and writes to the given output folder.
"""

import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.cli import main
from benchmarks.dataset import BENCHMARK_DIR

REPO = BENCHMARK_DIR.parent
FIXTURES = REPO / "tests" / "fixtures"


def cli(*args: str, cwd: Path = REPO) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(REPO)}
    return subprocess.run(
        [sys.executable, "-m", "benchmarks", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )


def test_validate() -> None:
    done = cli("validate")
    assert done.returncode == 0, done.stderr
    assert "slidefind-eval-v1: valid" in done.stdout
    assert "queries: 49 (44 answerable, 5 without an answer)" in done.stdout


def test_run_twice_and_compare(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    for out in (first, second):
        done = cli("run", "--quick", "--methods", "bm25f,bm25", "--out", str(out), cwd=tmp_path)
        assert done.returncode == 0, done.stderr
        assert "BM25F over 44 answerable queries:" in done.stdout
        assert sorted(p.name for p in out.iterdir()) == sorted(
            [
                "report.json",
                "query_metrics.csv",
                "query_latency.csv",
                "performance.csv",
                "report.md",
            ]
        )
    compared = cli("compare", str(first), str(second / "report.json"))
    assert compared.returncode == 0, compared.stdout + compared.stderr
    assert "Quality identical" in compared.stdout
    report = json.loads((first / "report.json").read_text(encoding="utf-8"))
    assert report["config"]["settings"]["iterations"] == 1
    assert report["config"]["settings"]["scale"] == []
    # Nothing is left behind next to the output.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["first", "second"]


def test_compare_reports_a_quality_difference(tmp_path: Path) -> None:
    out = tmp_path / "run"
    assert cli("run", "--quick", "--methods", "bm25f", "--out", str(out)).returncode == 0
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    report["quality"]["methods"]["bm25f"]["queries"][0]["metrics"]["precision@5"] = 0.123
    (tmp_path / "edited.json").write_text(json.dumps(report), encoding="utf-8")
    done = cli("compare", str(out), str(tmp_path / "edited.json"))
    assert done.returncode == 1
    assert "Quality DIFFERS" in done.stdout and "0.123" in done.stdout


def test_an_invalid_dataset_exits_2(tmp_path: Path) -> None:
    for name in ("benchmark.toml", "queries.csv"):
        shutil.copy(BENCHMARK_DIR / name, tmp_path / name)
    shutil.copytree(BENCHMARK_DIR / "corpus", tmp_path / "corpus")
    (tmp_path / "qrels.csv").write_text(
        "query_id,file,unit_number,grade\nq01,nope.pdf,1,5\n", encoding="utf-8"
    )
    for command in ("validate", "run"):
        done = cli(command, "--config", str(tmp_path / "benchmark.toml"))
        assert done.returncode == 2, command
        assert "invalid benchmark dataset" in done.stderr
        assert "grade must be 0, 1 or 2" in done.stderr
        assert "file 'nope.pdf' is not in the manifest" in done.stderr


def test_bad_arguments_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (
        ["run", "--scale", "a,b"],
        ["run", "--methods", "bm25"],
        ["run", "--iterations", "0"],
        [],
    ):
        with pytest.raises(SystemExit) as raised:
            main(argv)
        assert raised.value.code == 2, argv
    capsys.readouterr()


def test_pool_exports_unlabelled_candidates(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("sample.pdf", "sample.pptx"):
        shutil.copy(FIXTURES / name, corpus / name)
    queries = tmp_path / "queries.csv"
    queries.write_text(
        "query_id,split,text,need,answerable,features,type\n"
        "p1,dev,dijkstra,Dijkstra's algorithm.,yes,term,\n"
        'p2,dev,"""priority queue""",Priority queues.,yes,phrase,\n',
        encoding="utf-8",
    )
    out = tmp_path / "candidates.csv"
    done = cli("pool", "--corpus", str(corpus), "--queries", str(queries), "--out", str(out))
    assert done.returncode == 0, done.stderr
    with out.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert {(r["query_id"], r["file"], r["unit_number"]) for r in rows} == {
        ("p1", "sample.pdf", "1"),
        ("p1", "sample.pptx", "1"),
        ("p2", "sample.pptx", "1"),
    }
    assert all(r["grade"] == "" for r in rows)  # nothing is pre-judged
    for row in rows:
        found_by = row["found_by"].split(";")
        assert found_by and set(found_by) <= {"bm25f", "bm25", "tfidf", "overlap"}, row
        assert len(found_by) == len(set(found_by)), row
    assert sorted(p.name for p in corpus.iterdir()) == ["sample.pdf", "sample.pptx"]  # read only


def test_make_corpus_into_another_folder(tmp_path: Path) -> None:
    config = tmp_path / "benchmark.toml"
    config.write_text(
        (BENCHMARK_DIR / "benchmark.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    for name in ("queries.csv", "qrels.csv"):
        shutil.copy(BENCHMARK_DIR / name, tmp_path / name)
    done = cli("make-corpus", "--config", str(config))
    assert done.returncode == 0, done.stderr
    assert "Wrote 12 files" in done.stdout
    assert cli("validate", "--config", str(config)).returncode == 0
