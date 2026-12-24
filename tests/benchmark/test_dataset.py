"""Loading and validating the benchmark dataset, and the shipped dataset itself."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from benchmarks.dataset import (
    BENCHMARK_DIR,
    FEATURES,
    DatasetError,
    corpus_digest,
    corpus_paths,
    file_sha256,
    load_dataset,
    unit_key,
)


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """A private copy of the shipped dataset; returns its benchmark.toml."""
    for name in ("benchmark.toml", "queries.csv", "qrels.csv"):
        shutil.copy(BENCHMARK_DIR / name, tmp_path / name)
    shutil.copytree(BENCHMARK_DIR / "corpus", tmp_path / "corpus")
    return tmp_path / "benchmark.toml"


def edit(path: Path, change: Callable[[str], str]) -> None:
    text = path.read_text(encoding="utf-8")
    changed = change(text)
    assert changed != text, "the edit did not change anything"
    path.write_text(changed, encoding="utf-8")


def problems_of(config: Path) -> list[str]:
    with pytest.raises(DatasetError) as raised:
        load_dataset(config)
    return raised.value.problems


# --- the shipped dataset ------------------------------------------------------------------


def test_the_shipped_dataset_is_valid_and_matches_its_hashes() -> None:
    dataset = load_dataset()
    files = dataset.manifest.files
    assert len(files) == 12
    assert {f.file_type for f in files} == {"pdf", "pptx"}
    assert sum(1 for f in files if f.expect == "failed") == 1
    assert dataset.manifest.unit_count == 36
    assert dataset.manifest.corpus_sha256 == corpus_digest((f.path, f.sha256) for f in files)
    for f in files:
        assert file_sha256(dataset.root / f.path) == f.sha256
        assert "\\" not in f.path and not f.path.startswith("/")


def test_the_shipped_queries_cover_the_required_behaviour() -> None:
    dataset = load_dataset()
    queries = dataset.queries
    assert 40 <= len(queries) <= 50  # SPEC: start with 40 to 50 queries
    assert {q.split for q in queries} == {"dev", "test"}
    no_answer = [q for q in queries if not q.answerable]
    assert {q.split for q in no_answer} == {"dev", "test"}
    features = {f for q in queries for f in q.features}
    for required in (
        "phrase",
        "phrase_order",
        "stem",
        "exact_inflection",
        "technical",
        "title",
        "doc_title",
        "notes",
        "body",
        "ambiguous",
        "no_answer",
        "filter",
    ):
        assert required in features, required
    assert all(q.need for q in queries)
    # Relevant units exist in both formats and every grade is used.
    relevant = [j for j in dataset.judgments if j.grade > 0]
    types = {dataset.manifest.file(j.file).file_type for j in relevant}  # type: ignore[union-attr]
    assert types == {"pdf", "pptx"}
    assert {j.grade for j in dataset.judgments} == {0, 1, 2}
    # Pairs that differ only in inflection or phrasing have the same judgments.
    for a, b in (("q01", "q02"), ("q11", "q12"), ("q20", "q21"), ("q08", "q09"), ("q08", "q10")):
        assert dataset.grades(a) == dataset.grades(b), (a, b)


def test_unit_keys_are_stable_strings() -> None:
    assert unit_key("web/http-fundamentals.pdf", 2) == "web/http-fundamentals.pdf#2"
    dataset = load_dataset()
    assert dataset.grades("q07") == {
        "algorithms/graph-algorithms.pptx#4": 2,
        "algorithms/heaps-and-priority-queues.pdf#2": 0,
        "algorithms/graph-algorithms.pptx#5": 0,
    }
    assert dataset.relevant_grades("q07") == [2]
    assert dataset.relevant_grades("q05") == []


def test_corpus_paths_read_only_the_paths(copy: Path) -> None:
    root, manifest = corpus_paths(copy)
    assert root == (copy.parent / "corpus" / "files").resolve()
    assert manifest == (copy.parent / "corpus" / "manifest.json").resolve()
    with pytest.raises(DatasetError, match="cannot read corpus"):
        corpus_paths(copy.parent / "missing.toml")


# --- configuration -----------------------------------------------------------------------


def test_missing_and_malformed_configuration(copy: Path, tmp_path: Path) -> None:
    assert problems_of(tmp_path / "nope.toml") == [
        f"configuration not found: {tmp_path / 'nope.toml'}"
    ]
    bad = tmp_path / "bad.toml"
    bad.write_text("[dataset\nname = 1", encoding="utf-8")
    assert problems_of(bad)[0].startswith("benchmark.toml is not valid TOML")
    edit(copy, lambda t: t.replace('qrels = "qrels.csv"\n', ""))
    assert problems_of(copy) == ["benchmark.toml: [dataset] is missing qrels"]


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ('judgments = "complete"', 'judgments = "guess"', "judgments must be one of"),
        ("precision_k = 5", "precision_k = 0", "precision_k must be an integer >= 1"),
        ("ndcg_k = 10", "ndcg_k = 60", "cut-offs above 50"),
        ("iterations = 3", 'iterations = "3"', "iterations must be an integer >= 1"),
        ("warmup = 1", "warmup = -1", "warmup must be an integer >= 0"),
        (
            'methods = ["bm25f", "bm25", "tfidf", "overlap"]',
            'methods = ["bm25"]',
            "including bm25f",
        ),
        (
            'methods = ["bm25f", "bm25", "tfidf", "overlap"]',
            'methods = ["bm25f", "magic"]',
            "including bm25f",
        ),
        ("scale = [0, 40, 160]", "scale = [0, -4]", "scale must be a list of integers"),
    ],
)
def test_invalid_settings(copy: Path, old: str, new: str, expected: str) -> None:
    edit(copy, lambda t: t.replace(old, new))
    assert any(expected in p for p in problems_of(copy)), problems_of(copy)


# --- manifest and corpus -------------------------------------------------------------------


def test_a_changed_corpus_file_is_detected(copy: Path) -> None:
    target = copy.parent / "corpus" / "files" / "web" / "http-fundamentals.pdf"
    target.write_bytes(target.read_bytes() + b"%changed")
    assert any("web/http-fundamentals.pdf: SHA-256 differs" in p for p in problems_of(copy))


def test_missing_and_extra_corpus_files_are_detected(copy: Path) -> None:
    files = copy.parent / "corpus" / "files"
    (files / "web" / "http-fundamentals.pdf").unlink()
    (files / "extra.pdf").write_bytes(b"%PDF-1.4")
    problems = problems_of(copy)
    assert any(
        "web/http-fundamentals.pdf: listed in the manifest but missing" in p for p in problems
    )
    assert "extra.pdf: in the corpus folder but not in the manifest" in problems


def test_a_missing_corpus_folder_or_manifest(copy: Path) -> None:
    shutil.rmtree(copy.parent / "corpus" / "files")
    assert any("corpus folder not found" in p for p in problems_of(copy))
    (copy.parent / "corpus" / "manifest.json").unlink()
    assert any("manifest not found" in p for p in problems_of(copy))


def test_invalid_manifest_entries(copy: Path) -> None:
    manifest_path = copy.parent / "corpus" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"][0]["path"] = "../outside.pdf"
    manifest["files"][1]["file_type"] = "docx"
    manifest["files"][2]["units"] = 0
    del manifest["files"][3]["sha256"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    problems = problems_of(copy)
    assert any("path must be relative" in p for p in problems)
    assert any("file_type must be pdf or pptx" in p for p in problems)
    assert any("an indexed file needs units >= 1" in p for p in problems)
    assert any("missing or invalid field" in p for p in problems)


def test_a_manifest_that_is_not_json_or_lists_nothing(copy: Path) -> None:
    manifest_path = copy.parent / "corpus" / "manifest.json"
    manifest_path.write_text("{not json", encoding="utf-8")
    assert any("manifest is not valid JSON" in p for p in problems_of(copy))
    manifest_path.write_text('{"files": []}', encoding="utf-8")
    shutil.rmtree(copy.parent / "corpus" / "files")
    (copy.parent / "corpus" / "files").mkdir()
    assert "the manifest lists no files" in problems_of(copy)


# --- queries ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("q02,test,heaps", "q01,test,heaps", "duplicate query_id q01"),
        ("q02,test,heaps", "q02,train,heaps", "split must be dev or test"),
        ("q44,test,kubernetes,", "q44,test,,", "empty query text"),
        ("Material about the C# language.", "", "needs a written information need"),
        (
            "not covered by the corpus.,no,term",
            "not covered by the corpus.,maybe,term",
            "answerable must be yes or no",
        ),
        ("term;ambiguous;body,\nq02", "term;sparkle;body,\nq02", "unknown features ['sparkle']"),
        ("phrase;filter;body,pptx", "phrase;filter;body,docx", "type must be empty, pdf or pptx"),
        ("query_id,split,text", "id,split,text", "columns must be"),
    ],
)
def test_invalid_queries(copy: Path, old: str, new: str, expected: str) -> None:
    edit(copy.parent / "queries.csv", lambda t: t.replace(old, new, 1))
    assert any(expected in p for p in problems_of(copy)), problems_of(copy)


def test_an_empty_query_file(copy: Path) -> None:
    (copy.parent / "queries.csv").write_text(
        "query_id,split,text,need,answerable,features,type\n", encoding="utf-8"
    )
    (copy.parent / "qrels.csv").write_text("query_id,file,unit_number,grade\n", encoding="utf-8")
    assert problems_of(copy) == ["queries.csv: no queries"]


def test_a_row_with_too_many_fields(copy: Path) -> None:
    edit(
        copy.parent / "queries.csv", lambda t: t.replace("q16,test,BFS,", "q16,test,BFS,extra,", 1)
    )
    assert any("wrong number of fields" in p for p in problems_of(copy))


# --- judgments -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q99,algorithms/graph-algorithms.pptx,2,2",
            "unknown query_id 'q99'",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph-algorithms.pptx,2,3",
            "grade must be 0, 1 or 2",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph-algorithms.pptx,two,2",
            "must be integers",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph.pptx,2,2",
            "is not in the manifest",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph-algorithms.pptx,9,2",
            "has no unit 9",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph-algorithms.pptx,2,0",
            "q16: answerable but has no judgment with grade > 0",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph-algorithms.pptx,2,2\nq16,algorithms/graph-algorithms.pptx,2,1",
            "duplicate judgment for q16",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,algorithms/graph-algorithms.pptx,2,2\nq44,web/http-fundamentals.pdf,1,2",
            "q44: answerable=no but has relevant judgments",
        ),
        (
            "q47,algorithms/sorting-algorithms.pptx,3,1",
            "q47,algorithms/sorting-algorithms.pptx,3,1\n"
            "q47,algorithms/heaps-and-priority-queues.pdf,1,2",
            "filters to pptx but judges a pdf unit relevant",
        ),
        (
            "q16,algorithms/graph-algorithms.pptx,2,2",
            "q16,misc/broken-slides.pptx,1,2",
            "has no unit 1",
        ),
    ],
)
def test_invalid_judgments(copy: Path, old: str, new: str, expected: str) -> None:
    edit(copy.parent / "qrels.csv", lambda t: t.replace(old, new, 1))
    assert any(expected in p for p in problems_of(copy)), problems_of(copy)


def test_every_problem_is_reported_at_once(copy: Path) -> None:
    edit(
        copy.parent / "qrels.csv",
        lambda t: t.replace(
            "q16,algorithms/graph-algorithms.pptx,2,2", "q16,algorithms/graph-algorithms.pptx,2,7"
        ),
    )
    edit(copy.parent / "queries.csv", lambda t: t.replace("q02,test,heaps", "q02,train,heaps"))
    problems = problems_of(copy)
    assert problems == [
        "queries.csv:3: split must be dev or test, got 'train'",
        "qrels.csv:72: grade must be 0, 1 or 2, got 7",
    ]
    assert str(DatasetError(problems)) == "invalid benchmark dataset:\n  - " + "\n  - ".join(
        problems
    )


def test_unanswerable_queries_must_be_tagged(copy: Path) -> None:
    edit(
        copy.parent / "queries.csv",
        lambda t: t.replace(
            "not covered by the corpus.,no,term;no_answer", "not covered by the corpus.,no,term"
        ),
    )
    assert "q44: unanswerable queries carry the no_answer feature" in problems_of(copy)


def test_feature_names_are_documented() -> None:
    readme = (BENCHMARK_DIR / "README.md").read_text(encoding="utf-8")
    for feature in FEATURES:
        assert f"`{feature}`" in readme, feature
