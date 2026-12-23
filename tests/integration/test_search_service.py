"""SearchService over the real B2 analyzer, B3 SQLite index and B4 ranker.

Expected scores are hand calculations of the SPEC formula (k1 1.2, b 0.75,
body weight 1.0), written as literals, not produced by the ranker.
"""

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from slidefind.api.schemas import SearchResponse
from slidefind.index import IndexStore, NotFoundError
from slidefind.parsing import default_registry
from slidefind.ranking import BM25F
from slidefind.search import QueryTooLongError, SearchPage, SearchService, to_api_dict
from tests.integration.search_support import ANALYZER, RecordingReader, add_document, unit_id

TOLERANCE = 1e-12
FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def store() -> Iterator[IndexStore]:
    with IndexStore.open(":memory:") as opened:
        yield opened


@pytest.fixture
def collection(store: IndexStore) -> int:
    return store.repository.add_collection("library").id


def service(store: IndexStore) -> SearchService:
    return SearchService.from_store(store, ANALYZER)


def units(page: SearchPage) -> list[int]:
    return [r.unit_id for r in page.results]


@pytest.fixture
def graphs(store: IndexStore, collection: int) -> dict[str, int]:
    """Three one-page PDFs, body only. Lengths 3, 2 and 5; average 10/3."""
    ids = {}
    for name, body in (
        ("u1.pdf", "graph search algorithms"),
        ("u2.pdf", "graph theory"),
        ("u3.pdf", "sorting algorithms and graph search"),
    ):
        ids[name] = unit_id(store, add_document(store, collection, name, [{"body": body}]))
    return ids


# --- ranking against hand-calculated values ---------------------------------------------


def test_bare_terms_are_or_combined_and_ranked(
    store: IndexStore, collection: int, graphs: dict[str, int]
) -> None:
    # idf(graph) = ln(1 + 0.5/3.5), df 3; idf(search) = ln(1.6), df 2.
    # norm = 0.25 + 0.75 * len / (10/3): u1 0.925, u2 0.7, u3 1.375.
    page = service(store).search(collection, "graph search")

    assert units(page) == [graphs["u1.pdf"], graphs["u3.pdf"], graphs["u2.pdf"]]
    scores = [r.score for r in page.results]
    assert scores == pytest.approx(
        [0.28603555538874803, 0.2277490648567012, 0.0725714090350666], abs=TOLERANCE
    )
    first = page.results[0]
    assert [t.term for t in first.explanation] == ["graph", "search"]
    assert first.explanation[0].idf == pytest.approx(0.13353139262452257, abs=TOLERANCE)
    assert first.explanation[1].idf == pytest.approx(0.47000362924573563, abs=TOLERANCE)
    assert first.explanation[0].score == pytest.approx(0.06328502020119554, abs=TOLERANCE)
    assert first.explanation[1].score == pytest.approx(0.22275053518755247, abs=TOLERANCE)
    assert page.total == 3


def test_a_phrase_filters_but_scores_through_its_words(
    store: IndexStore, collection: int, graphs: dict[str, int]
) -> None:
    page = service(store).search(collection, '"graph search"')

    assert units(page) == [graphs["u1.pdf"], graphs["u3.pdf"]]  # u2 has no "graph search"
    assert [r.score for r in page.results] == pytest.approx(
        [0.28603555538874803, 0.2277490648567012], abs=TOLERANCE
    )
    assert service(store).search(collection, '"search graph"').total == 0  # wrong order


def test_bare_terms_rank_within_the_phrase_matches(
    store: IndexStore, collection: int, graphs: dict[str, int]
) -> None:
    page = service(store).search(collection, '"graph search" theory')
    # "theory" only occurs in u2, which does not contain the phrase.
    assert units(page) == [graphs["u1.pdf"], graphs["u3.pdf"]]
    assert all("theory" not in [t.term for t in r.explanation] for r in page.results)


def test_multiple_phrases_are_and_combined(
    store: IndexStore, collection: int, graphs: dict[str, int]
) -> None:
    assert units(service(store).search(collection, '"graph search" "sorting algorithms"')) == [
        graphs["u3.pdf"]
    ]
    assert service(store).search(collection, '"graph search" "graph theory"').total == 0


def test_repeated_query_terms_do_not_change_scores(
    store: IndexStore, collection: int, graphs: dict[str, int]
) -> None:
    once = service(store).search(collection, "graph search")
    repeated = service(store).search(collection, "graph Graph search graph SEARCH")
    assert [(r.unit_id, r.score) for r in repeated.results] == [
        (r.unit_id, r.score) for r in once.results
    ]


def test_ties_are_broken_by_unit_id(store: IndexStore, collection: int) -> None:
    ids = [
        unit_id(store, add_document(store, collection, f"{name}.pdf", [{"body": f"zebra {name}"}]))
        for name in ("c", "a", "b")
    ]
    page = service(store).search(collection, "zebra")
    assert units(page) == sorted(ids)
    assert len({r.score for r in page.results}) == 1


# --- exact and stem spaces ---------------------------------------------------------------


def test_bare_terms_use_the_stem_space_and_never_the_raw_word(
    store: IndexStore, collection: int
) -> None:
    add_document(store, collection, "fruit.pdf", [{"body": "an apple and cherries"}])
    reader = RecordingReader(store.reader)
    searcher = SearchService(reader, store.repository, ANALYZER, BM25F(), store.snapshot)

    page = searcher.search(collection, "Apples cherry")

    assert page.total == 1
    assert reader.calls == [("appl", "stem"), ("cherri", "stem")]
    assert ("Apples", "stem") not in reader.calls and ("apples", "stem") not in reader.calls


def test_phrases_use_the_exact_space(store: IndexStore, collection: int) -> None:
    add_document(store, collection, "fruit.pdf", [{"body": "an apple pie"}])
    reader = RecordingReader(store.reader)
    searcher = SearchService(reader, store.repository, ANALYZER, BM25F(), store.snapshot)

    assert searcher.search(collection, '"apple pie"').total == 1
    assert ("apple", "exact") in reader.calls and ("pie", "exact") in reader.calls
    # The exact space keeps the inflection: "apples pie" is a different phrase.
    assert searcher.search(collection, '"apples pie"').total == 0
    assert searcher.search(collection, "apples pie").total == 1  # bare terms are stemmed


def test_terms_that_stemming_leaves_unchanged(store: IndexStore, collection: int) -> None:
    add_document(store, collection, "a.pdf", [{"body": "graph x_i 3.14 C++"}])
    for query in ("graph", "x_i", "3.14", "C++"):
        assert service(store).search(collection, query).total == 1, query


# --- fields ------------------------------------------------------------------------------


def test_a_phrase_never_spans_two_fields(store: IndexStore, collection: int) -> None:
    split = add_document(
        store, collection, "split.pdf", [{"title": "machine", "body": "learning methods"}]
    )
    together = add_document(
        store, collection, "together.pdf", [{"body": "machine learning methods"}]
    )
    phrase = service(store).search(collection, '"machine learning"')
    assert units(phrase) == [unit_id(store, together)]
    bare = service(store).search(collection, "machine learning")
    assert set(units(bare)) == {unit_id(store, split), unit_id(store, together)}


def test_phrase_in_notes_or_title_and_its_snippet(store: IndexStore, collection: int) -> None:
    in_notes = add_document(
        store,
        collection,
        "deck.pptx",
        [{"title": "Heaps", "body": "binary heap", "notes": "a priority queue in practice"}],
        file_type="pptx",
    )
    in_title = add_document(
        store, collection, "other.pptx", [{"title": "Priority Queue", "body": "x"}],
        file_type="pptx",
    )
    page = service(store).search(collection, '"priority queue"')

    assert set(units(page)) == {unit_id(store, in_notes), unit_id(store, in_title)}
    by_unit = {r.unit_id: r for r in page.results}
    notes_result = by_unit[unit_id(store, in_notes)]
    assert notes_result.snippet.field == "notes"
    s, e = notes_result.snippet.highlights[0]
    assert notes_result.snippet.text[s:e] == "priority queue"
    assert (notes_result.section, notes_result.unit_kind, notes_result.unit_number) == (
        "Heaps",
        "slide",
        1,
    )


def test_repeated_words_and_compounds_in_phrases(store: IndexStore, collection: int) -> None:
    yes = add_document(store, collection, "yes.pdf", [{"body": "to be or not to be"}])
    add_document(store, collection, "no.pdf", [{"body": "to be or not"}])
    net = add_document(store, collection, "net.pdf", [{"body": "the TCP/IP stack layers"}])
    plain = add_document(store, collection, "plain.pdf", [{"body": "the TCP IP stack layers"}])

    assert units(service(store).search(collection, '"to be or not to be"')) == [
        unit_id(store, yes)
    ]
    # The compound must be present for a phrase that contains it ...
    assert units(service(store).search(collection, '"TCP/IP stack"')) == [unit_id(store, net)]
    # ... but its parts take ordinary positions, so "IP stack" matches both texts.
    assert set(units(service(store).search(collection, '"IP stack"'))) == {
        unit_id(store, net),
        unit_id(store, plain),
    }


# --- filters, pagination, isolation ------------------------------------------------------


def test_filters_do_not_change_scores(store: IndexStore, collection: int) -> None:
    pdf = add_document(store, collection, "lectures/graphs.pdf", [{"body": "graph walk"}])
    deck = add_document(
        store, collection, "slides/Graphs.pptx", [{"body": "graph graph tree"}], file_type="pptx"
    )
    other = add_document(store, collection, "misc/notes.pdf", [{"body": "graph only"}])
    everything = {r.unit_id: r.score for r in service(store).search(collection, "graph").results}

    pdf_only = service(store).search(collection, "graph", file_type="pdf")
    assert set(units(pdf_only)) == {unit_id(store, pdf), unit_id(store, other)}
    pptx_only = service(store).search(collection, "graph", file_type="pptx")
    assert units(pptx_only) == [unit_id(store, deck)]
    named = service(store).search(collection, "graph", name="GRAPHS")
    assert set(units(named)) == {unit_id(store, pdf), unit_id(store, deck)}
    assert named.total == 2
    for page in (pdf_only, pptx_only, named):
        for result in page.results:
            assert result.score == everything[result.unit_id]


def test_pagination_is_stable(store: IndexStore, collection: int) -> None:
    for n in range(12):
        add_document(store, collection, f"d{n:02}.pdf", [{"body": "common " + "pad " * n}])
    full = service(store).search(collection, "common", limit=50)
    pages = [service(store).search(collection, "common", limit=5, offset=o) for o in (0, 5, 10)]

    assert full.total == 12 and all(p.total == 12 for p in pages)
    assert [u for p in pages for u in units(p)] == units(full)
    assert [len(p.results) for p in pages] == [5, 5, 2]
    assert service(store).search(collection, "common", offset=40).results == ()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 51}, "limit"),
        ({"offset": -1}, "offset"),
        ({"file_type": "docx"}, "file_type"),
    ],
)
def test_invalid_arguments(
    store: IndexStore, collection: int, kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        service(store).search(collection, "x", **kwargs)  # type: ignore[arg-type]


def test_collections_are_isolated(store: IndexStore) -> None:
    first = store.repository.add_collection("first").id
    second = store.repository.add_collection("second").id
    add_document(store, first, "a.pdf", [{"body": "shared word"}])
    add_document(store, second, "a.pdf", [{"body": "shared word"}])
    add_document(store, second, "b.pdf", [{"body": "other"}])

    in_first = service(store).search(first, "shared")
    in_second = service(store).search(second, "shared")
    assert in_first.total == 1 and in_second.total == 1
    assert in_first.results[0].unit_id != in_second.results[0].unit_id
    # Statistics are per collection: N = 1 vs N = 2 gives different idf.
    assert in_first.results[0].explanation[0].idf == pytest.approx(
        0.28768207245178085, abs=TOLERANCE
    )
    assert in_second.results[0].explanation[0].idf == pytest.approx(
        0.6931471805599453, abs=TOLERANCE
    )


# --- edge cases --------------------------------------------------------------------------


def test_queries_with_nothing_to_search(store: IndexStore, collection: int) -> None:
    add_document(store, collection, "a.pdf", [{"body": "words"}])
    reader = RecordingReader(store.reader)
    searcher = SearchService(reader, store.repository, ANALYZER, BM25F(), store.snapshot)
    for query in ("", "   ", "!!! --- ...", '""', "absentword"):
        page = searcher.search(collection, query)
        assert (page.total, page.results) == (0, ())
    assert reader.calls == [("absentword", "stem")]  # nothing looked up for empty queries


def test_only_stop_words_are_searched_when_nothing_else_remains(
    store: IndexStore, collection: int
) -> None:
    add_document(store, collection, "a.pdf", [{"body": "the end"}])
    add_document(store, collection, "b.pdf", [{"body": "end"}])
    assert service(store).search(collection, "the").total == 1
    assert service(store).search(collection, "the end").total == 2  # "the" dropped


def test_too_long_query_and_unknown_collection(store: IndexStore, collection: int) -> None:
    assert service(store).search(collection, "a" * 500).total == 0
    with pytest.raises(QueryTooLongError):
        service(store).search(collection, "a" * 501)
    with pytest.raises(NotFoundError):
        service(store).search(999, "graph")


def test_empty_collection(store: IndexStore, collection: int) -> None:
    assert service(store).search(collection, "graph").total == 0


def test_all_reads_happen_inside_one_snapshot(store: IndexStore, collection: int) -> None:
    add_document(store, collection, "a.pdf", [{"body": "graph"}])
    entered: list[bool] = []
    reader = RecordingReader(store.reader)

    @contextmanager
    def snapshot() -> Iterator[None]:
        entered.append(True)
        before = len(reader.calls)
        with store.snapshot():
            yield
        assert len(reader.calls) > before

    searcher = SearchService(reader, store.repository, ANALYZER, BM25F(), snapshot)
    assert searcher.search(collection, "graph").total == 1
    assert entered == [True]


# --- result shape ------------------------------------------------------------------------


def test_result_fields_and_api_shape(store: IndexStore, collection: int) -> None:
    document = add_document(
        store,
        collection,
        ["z/copy.pptx", "a/graphs.pptx"],
        [{"doc_title": "Graphs", "title": "Dijkstra's algorithm", "body": "relax every edge"}],
        file_type="pptx",
        title="Graphs",
    )
    page = service(store).search(collection, "dijkstra")

    result = page.results[0]
    assert (result.document_id, result.document_name, result.document_title) == (
        document,
        "graphs.pptx",
        "Graphs",
    )
    assert result.paths == ("a/graphs.pptx", "z/copy.pptx")
    assert (result.file_type, result.unit_kind, result.unit_number) == ("pptx", "slide", 1)
    assert result.section == "Dijkstra's algorithm"
    assert result.snippet.field == "title"
    payload = to_api_dict(page)
    validated = SearchResponse.model_validate(payload)
    assert validated.total == 1
    assert validated.results[0].explanation[0].term == "dijkstra"
    assert payload["results"][0]["snippet"]["highlights"] == [[0, 8]]


def test_spec_technical_queries_find_the_right_fixture_units(
    store: IndexStore, collection: int, tmp_path: Path
) -> None:
    registry = default_registry()
    for name in ("sample.pdf", "sample.pptx"):
        shutil.copy(FIXTURES / name, tmp_path / name)
        parsed = registry.parse(tmp_path / name)
        doc = store.writer({"pdf": "p", "pptx": "p"}).upsert_document(
            collection, name, parsed, ANALYZER
        )
        store.repository.put_file(
            collection, name, size=1, mtime_ns=1, status="indexed", document_id=doc
        )
    add_document(
        store, collection, "notation.pdf", [{"body": "A* search, C# code, x_i = 3.14"}]
    )

    def top(query: str) -> tuple[str, int]:
        page = service(store).search(collection, query)
        assert page.results, query
        return page.results[0].document_name, page.results[0].unit_number

    assert top("C++") == ("sample.pdf", 1)
    assert top("TCP/IP") == ("sample.pdf", 1)
    assert top('"O(n log n)"') == ("sample.pdf", 1)
    assert top('"O(E log V)"') == ("sample.pptx", 1)  # inside a table cell
    assert top('"priority queue"') == ("sample.pptx", 1)  # only in the speaker notes
    assert top("Graph Search") == ("sample.pptx", 1)  # the slide title weighs more
    assert top("A*") == ("notation.pdf", 1)
    assert top("C#") == ("notation.pdf", 1)
    assert top("x_i") == ("notation.pdf", 1)
    assert top("3.14") == ("notation.pdf", 1)
    dijkstra = {(r.document_name, r.unit_number) for r in service(store).search(
        collection, "Dijkstra's"
    ).results}
    assert dijkstra == {("sample.pdf", 1), ("sample.pptx", 1)}
    assert service(store).search(collection, "a*b").total == 0  # not the A* token
