"""B5 indexing followed by B6 search, on real PDF and PPTX files and a real SQLite file.

Nothing is written to the index except through the B5 Indexer, and every
answer comes from SearchService, so these tests cover the seam between them:
exact and stem lookup, phrases, ranking, snippets, duplicates, incremental
runs and failures.
"""

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore
from slidefind.indexing import JobManager
from slidefind.parsing import default_registry
from slidefind.search import SearchPage, SearchService
from tests.fixtures.builders import corrupt_zip_copy
from tests.integration.indexing_support import (
    ANALYZER,
    bump_mtime,
    orphan_documents,
    pdf,
    pptx,
    rewrite,
    run,
)

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "library"
    folder.mkdir()
    return folder


@pytest.fixture
def store(tmp_path: Path) -> Iterator[IndexStore]:
    with IndexStore.open(tmp_path / "index.db") as opened:
        yield opened


@pytest.fixture
def collection(store: IndexStore, root: Path) -> int:
    return store.repository.add_collection(str(root)).id


def search(store: IndexStore, collection_id: int, query: str, **kwargs: object) -> SearchPage:
    return SearchService.from_store(store, ANALYZER).search(collection_id, query, **kwargs)  # type: ignore[arg-type]


def hits(page: SearchPage) -> list[tuple[str, int]]:
    """(first linked path, unit number) of each result, in rank order."""
    return [(r.paths[0], r.unit_number) for r in page.results]


def copy_fixtures(root: Path, *names: str) -> None:
    for name in names:
        shutil.copy(FIXTURES / name, root / name)


def test_fixtures_indexed_by_b5_answer_the_spec_queries(
    store: IndexStore, collection: int, root: Path
) -> None:
    copy_fixtures(root, "sample.pdf", "sample.pptx", "sample-duplicate.pdf", "corrupt.pdf")
    report = run(store, collection)
    assert (report.indexed, report.relinked, report.failed, report.duplicates) == (2, 1, 1, 1)

    def top(query: str) -> tuple[str, int]:
        page = search(store, collection, query)
        assert page.results, query
        return page.results[0].paths[0], page.results[0].unit_number

    # The PDF and its byte-identical copy are one document, listed under its first path.
    assert top("C++") == ("sample-duplicate.pdf", 1)
    assert top("TCP/IP") == ("sample-duplicate.pdf", 1)
    assert top('"O(n log n)"') == ("sample-duplicate.pdf", 1)
    assert top('"O(E log V)"') == ("sample.pptx", 1)
    assert top('"priority queue"') == ("sample.pptx", 1)  # only in the speaker notes
    assert top("Graph Search") == ("sample.pptx", 1)  # the slide title weighs more
    dijkstra = search(store, collection, "Dijkstra's")
    assert {(r.file_type, r.unit_number) for r in dijkstra.results} == {("pdf", 1), ("pptx", 1)}
    assert search(store, collection, "a*b").total == 0


def test_duplicate_files_are_one_result_that_lists_every_path(
    store: IndexStore, collection: int, root: Path
) -> None:
    copy_fixtures(root, "sample.pdf", "sample-duplicate.pdf")
    run(store, collection)
    page = search(store, collection, '"O(n log n)"')
    assert page.total == 1
    assert page.results[0].paths == ("sample-duplicate.pdf", "sample.pdf")
    assert page.results[0].document_name == "sample-duplicate.pdf"


def test_stem_space_for_bare_terms_and_exact_space_for_phrases(
    store: IndexStore, collection: int, root: Path
) -> None:
    pdf(root / "a.pdf", "Heaps are used for scheduling", "A heap sorts the heaped items")
    run(store, collection)
    # Bare terms stem: "heaps" finds "heap" and "Heaps"; both pages match.
    assert sorted(hits(search(store, collection, "heaps"))) == [("a.pdf", 1), ("a.pdf", 2)]
    # Phrases are exact: the plural is a different word from the singular.
    assert hits(search(store, collection, '"heaps are"')) == [("a.pdf", 1)]
    assert search(store, collection, '"heap are"').total == 0
    assert hits(search(store, collection, '"a heap sorts"')) == [("a.pdf", 2)]


def test_phrases_need_adjacent_words_inside_one_field(
    store: IndexStore, collection: int, root: Path
) -> None:
    pptx(
        root / "deck.pptx",
        [
            ("Shortest", "path algorithms", None),
            ("Other", "the shortest path problem", None),
            ("Notes only", "nothing here", "a priority queue in the notes"),
        ],
        title="Deck",
    )
    run(store, collection)
    # Title "Shortest" and body "path ..." are different fields, so slide 1 is no match.
    assert hits(search(store, collection, '"shortest path"')) == [("deck.pptx", 2)]
    assert hits(search(store, collection, '"priority queue"')) == [("deck.pptx", 3)]
    both = search(store, collection, '"shortest path" "path problem"')
    assert hits(both) == [("deck.pptx", 2)]
    assert search(store, collection, '"path shortest"').total == 0


def test_ranking_explanations_and_scores_come_from_the_ranker(
    store: IndexStore, collection: int, root: Path
) -> None:
    pptx(
        root / "deck.pptx",
        [
            ("Dijkstra", "an algorithm", None),
            ("Other", "dijkstra appears once in the body", None),
        ],
        title="Deck",
    )
    pdf(root / "x.pdf", "unrelated words only")
    run(store, collection)
    page = search(store, collection, "dijkstra")
    assert hits(page) == [("deck.pptx", 1), ("deck.pptx", 2)]  # a title hit outweighs a body hit
    first, second = page.results
    assert first.score > second.score > 0
    assert [t.term for t in first.explanation] == ["dijkstra"]
    assert first.explanation[0].score == pytest.approx(first.score)
    assert first.section == "Dijkstra"


def test_snippets_and_highlights_point_at_the_matched_text(
    store: IndexStore, collection: int, root: Path
) -> None:
    filler = "lorem ipsum dolor sit amet " * 20
    pdf(root / "long.pdf", f"{filler} the priority queue is a heap {filler}")
    run(store, collection)
    for query, expected in (
        ('"priority queue"', "priority queue"),
        ("heap", "heap"),
    ):
        page = search(store, collection, query)
        snippet = page.results[0].snippet
        assert snippet.highlights, query
        start, end = snippet.highlights[0]
        assert snippet.text[start:end].lower() == expected
        assert len(snippet.text) < 260
        assert "<" not in snippet.text  # plain text, never HTML


def test_incremental_runs_keep_search_correct(
    store: IndexStore, collection: int, root: Path
) -> None:
    pdf(root / "a.pdf", "alpha topic")
    pdf(root / "b.pdf", "beta topic")
    run(store, collection)
    before = search(store, collection, "topic")
    assert sorted(hits(before)) == [("a.pdf", 1), ("b.pdf", 1)]

    # No change: same results, same scores, nothing re-indexed.
    again = run(store, collection)
    assert (again.unchanged, again.indexed) == (2, 0)
    assert [(r.paths, r.score) for r in search(store, collection, "topic").results] == [
        (r.paths, r.score) for r in before.results
    ]

    # Modify one file, add one, delete one.
    pdf(root / "a.pdf", "gamma subject")
    bump_mtime(root / "a.pdf")
    pdf(root / "c.pdf", "delta topic")
    (root / "b.pdf").unlink()
    run(store, collection)
    assert hits(search(store, collection, "topic")) == [("c.pdf", 1)]
    assert hits(search(store, collection, "gamma")) == [("a.pdf", 1)]
    assert search(store, collection, "alpha").total == 0
    assert search(store, collection, "beta").total == 0
    assert orphan_documents(store) == 0


def test_a_renamed_file_is_found_under_its_new_name_only(
    store: IndexStore, collection: int, root: Path
) -> None:
    pdf(root / "old.pdf", "unique zebra content")
    run(store, collection)
    (root / "old.pdf").rename(root / "new.pdf")
    report = run(store, collection)
    assert report.relinked == 1
    page = search(store, collection, "zebra")
    assert [r.paths for r in page.results] == [("new.pdf",)]


def test_no_stale_content_after_a_file_starts_failing(
    store: IndexStore, collection: int, root: Path
) -> None:
    pptx(root / "deck.pptx", [("Title", "obsolete walrus facts", None)], title="Deck")
    pdf(root / "keep.pdf", "walrus survives elsewhere")
    run(store, collection)
    assert search(store, collection, "walrus").total == 2

    corrupt_zip_copy(root / "deck.pptx", root / "deck.pptx")
    bump_mtime(root / "deck.pptx")
    report = run(store, collection)
    assert report.failed == 1
    page = search(store, collection, "walrus")
    assert hits(page) == [("keep.pdf", 1)]
    assert search(store, collection, "obsolete").total == 0
    assert orphan_documents(store) == 0

    # Still failing on the next run: still no stale content.
    run(store, collection)
    assert search(store, collection, "obsolete").total == 0

    # Fixed again: searchable again.
    pptx(root / "deck.pptx", [("Title", "recovered walrus facts", None)], title="Deck")
    bump_mtime(root / "deck.pptx", 20)
    run(store, collection)
    assert search(store, collection, "recovered").total == 1


def test_failing_duplicate_does_not_remove_content_another_file_still_has(
    store: IndexStore, collection: int, root: Path
) -> None:
    pdf(root / "a.pdf", "shared otter text")
    shutil.copy(root / "a.pdf", root / "b.pdf")
    run(store, collection)
    assert search(store, collection, "otter").results[0].paths == ("a.pdf", "b.pdf")

    rewrite(root / "b.pdf", b"not a pdf at all")
    run(store, collection)
    page = search(store, collection, "otter")
    assert [r.paths for r in page.results] == [("a.pdf",)]


def test_empty_and_invalid_queries_on_an_indexed_collection(
    store: IndexStore, collection: int, root: Path
) -> None:
    pdf(root / "a.pdf", "some words here")
    run(store, collection)
    for query in ("", "   ", "!!!", '""', '"', "the of and"):
        page = search(store, collection, query)
        assert (page.total, page.results) == (0, ()), query
    assert search(store, collection, '"unclosed quote').total == 0
    assert search(store, collection, "words").total == 1
    with pytest.raises(ValueError):
        search(store, collection, "words", limit=0)
    with pytest.raises(ValueError):
        search(store, collection, "x" * 501)


def test_type_and_name_filters_over_indexed_files(
    store: IndexStore, collection: int, root: Path
) -> None:
    pdf(root / "notes" / "a.pdf", "shared subject")
    pptx(root / "slides" / "b.pptx", [("T", "shared subject", None)], title="B")
    run(store, collection)
    everything = search(store, collection, "shared")
    assert everything.total == 2
    only_pdf = search(store, collection, "shared", file_type="pdf")
    assert hits(only_pdf) == [("notes/a.pdf", 1)]
    by_name = search(store, collection, "shared", name="SLIDES/")
    assert hits(by_name) == [("slides/b.pptx", 1)]
    scores = {r.paths[0]: r.score for r in everything.results}
    assert only_pdf.results[0].score == scores["notes/a.pdf"]  # filters never change scores


def test_search_through_a_job_started_by_the_job_manager(tmp_path: Path, root: Path) -> None:
    pdf(root / "a.pdf", "background indexed lemur")
    db = tmp_path / "jobs.db"
    with IndexStore.open(db) as setup:
        collection_id = setup.repository.add_collection(str(root)).id
    manager = JobManager(db, default_registry, TextAnalyzer)
    status = manager.wait(manager.start(collection_id).id, timeout=60)
    assert status.state == "completed"
    with IndexStore.open(db) as store:
        page = search(store, collection_id, "lemur")
        assert hits(page) == [("a.pdf", 1)]
