"""B4 ranking over the real B2 analyzer and B3 SQLite index.

The unit tests in tests/unit/test_ranking_*.py use hand-built postings and the
B0 fake reader. This file checks that the merged pieces fit together:
TextAnalyzer -> SqliteIndexWriter -> SqliteIndexReader -> rank_terms.

Expected values are hand calculations from the SPEC formula, written as
literals, not produced by the ranker.
"""

from collections.abc import Iterator

import pytest

from slidefind.analysis import TextAnalyzer
from slidefind.index import IndexStore
from slidefind.models import FieldName, ParsedDocument, ParsedUnit
from slidefind.ranking import BM25, BM25F, rank_terms

TOLERANCE = 1e-12
ANALYZER = TextAnalyzer()
PARSER_VERSIONS = {"pdf": "pdf-test", "pptx": "pptx-test"}


def unit(number: int, kind: str = "page", **fields: str) -> ParsedUnit:
    return ParsedUnit(number=number, kind=kind, fields=fields)  # type: ignore[arg-type]


def document(units: list[ParsedUnit], file_type: str = "pdf") -> ParsedDocument:
    return ParsedDocument(
        file_type=file_type,  # type: ignore[arg-type]
        title="Doc",
        metadata={},
        units=units,
        warnings=[],
    )


@pytest.fixture
def store() -> Iterator[IndexStore]:
    with IndexStore.open(":memory:") as opened:
        yield opened


def unit_id(store: IndexStore, document_id: int, number: int) -> int:
    found = store.repository.find_unit(document_id, number)
    assert found is not None
    return found.id


def stems(*words: str) -> list[str]:
    """Query terms for the stem space, produced the way a search service would.

    The stem space holds stemmed terms ("apple" is stored as "appl"), so a query
    is analyzed first and each token's ``.stem`` is looked up.
    """
    return [token.stem for word in words for token in ANALYZER.analyze(word)]


def test_spec_fixture_through_analyzer_index_and_ranker(store: IndexStore) -> None:
    """SPEC: D1 apple banana apple, D2 banana cherry, D3 cherry cherry cherry date."""
    collection = store.repository.add_collection("root").id
    writer = store.writer(PARSER_VERSIONS)
    ids = {
        name: writer.upsert_document(collection, name, document([unit(1, body=body)]), ANALYZER)
        for name, body in (
            ("d1", "apple banana apple"),
            ("d2", "banana cherry"),
            ("d3", "cherry cherry cherry date"),
        )
    }
    u1, u2, u3 = (unit_id(store, ids[name], 1) for name in ("d1", "d2", "d3"))

    stats = store.reader.stats(collection)
    assert stats.unit_count == 3
    assert stats.avg_field_len["body"] == 3.0

    assert stems("apple") == ["appl"]  # the stem space holds stemmed terms
    apple = rank_terms(store.reader, BM25(), collection, stems("apple"), "stem")
    banana = rank_terms(store.reader, BM25(), collection, stems("banana"), "stem")

    assert [(u.unit_id, round(u.score, 4)) for u in apple] == [(u1, 0.6130)]
    assert [(u.unit_id, round(u.score, 4)) for u in banana] == [(u2, 0.2474), (u1, 0.2136)]
    assert apple[0].score == pytest.approx(0.613018283132329, abs=TOLERANCE)
    assert banana[0].score == pytest.approx(0.2473703311819661, abs=TOLERANCE)
    assert banana[1].score == pytest.approx(0.2136380132935162, abs=TOLERANCE)
    assert u3 not in {u.unit_id for u in apple + banana}


def test_fields_stem_space_and_df_through_the_real_index(store: IndexStore) -> None:
    """A term in two fields of one unit counts once in df and combines in wtf.

    U1: title "graph search" (2 words), body "intro to graph theory" (4 words).
    U2: body "sorting algorithms and trees" (4 words).
    N = 2, average title length = (2 + 0) / 2 = 1, average body length = 4.
    "graph": df = 1. wtf = 2.5 * 1 / (0.25 + 0.75 * 2 / 1) + 1.0 * 1 / 1 = 2.428571...
    """
    collection = store.repository.add_collection("root").id
    writer = store.writer(PARSER_VERSIONS)
    first = writer.upsert_document(
        collection,
        "a",
        document([unit(1, title="graph search", body="intro to graph theory")]),
        ANALYZER,
    )
    second = writer.upsert_document(
        collection, "b", document([unit(1, body="sorting algorithms and trees")]), ANALYZER
    )
    u1, u2 = unit_id(store, first, 1), unit_id(store, second, 1)

    graph = rank_terms(store.reader, BM25F(), collection, ["graph"], "stem")
    assert [u.unit_id for u in graph] == [u1]
    assert graph[0].terms[0].idf == pytest.approx(0.6931471805599453, abs=TOLERANCE)  # ln 2
    assert graph[0].terms[0].weighted_tf == pytest.approx(2.428571428571429, abs=TOLERANCE)
    assert graph[0].score == pytest.approx(0.4639174043117744, abs=TOLERANCE)

    # Stem space: the query stem "algorithm" finds the indexed word "algorithms";
    # the exact space does not.
    stem = rank_terms(store.reader, BM25(), collection, ["algorithm"], "stem")
    exact = rank_terms(store.reader, BM25(), collection, ["algorithm"], "exact")
    exact_plural = rank_terms(store.reader, BM25(), collection, ["algorithms"], "exact")
    assert [u.unit_id for u in stem] == [u2]
    assert stem[0].score == pytest.approx(0.31506690025452055, abs=TOLERANCE)
    assert exact == []
    assert [u.unit_id for u in exact_plural] == [u2]


def test_compound_tokens_do_not_change_lengths_or_scores(store: IndexStore) -> None:
    """B2's compound tokens share positions, so B3's lengths count words only.

    "the tcp/ip stack" has four word positions (the, tcp, ip, stack). The
    compound token "tcp/ip" shares the position of "tcp", so it adds a term to
    the index but nothing to the field length. Five tokens, length four.
    """
    collection = store.repository.add_collection("root").id
    writer = store.writer(PARSER_VERSIONS)
    doc_id = writer.upsert_document(
        collection, "a", document([unit(1, body="the tcp/ip stack")]), ANALYZER
    )
    u1 = unit_id(store, doc_id, 1)

    assert len(ANALYZER.analyze("the tcp/ip stack")) == 5  # tokens, including the compound
    assert store.reader.field_lengths([u1])[u1]["body"] == 4  # word positions
    compound = rank_terms(store.reader, BM25(), collection, ["tcp/ip"], "exact")
    part = rank_terms(store.reader, BM25(), collection, ["tcp"], "exact")
    # N = 1, df = 1, tf = 1, length = average: idf = ln(1 + 0.5/1.5), wtf = 1.
    expected = 0.28768207245178085 * 1.0 / (1.2 + 1.0)
    assert compound[0].score == pytest.approx(expected, abs=TOLERANCE)
    assert part[0].score == pytest.approx(expected, abs=TOLERANCE)


def test_ranking_follows_replacement_and_deletion(store: IndexStore) -> None:
    collection = store.repository.add_collection("root").id
    writer = store.writer(PARSER_VERSIONS)
    kept_doc = document([unit(1, body="alpha beta")])
    gone_doc = document([unit(1, body="alpha gamma")])
    kept = writer.upsert_document(collection, "a", kept_doc, ANALYZER)
    gone = writer.upsert_document(collection, "b", gone_doc, ANALYZER)
    assert len(rank_terms(store.reader, BM25(), collection, stems("alpha"), "stem")) == 2

    writer.delete_document(gone)
    after_delete = rank_terms(store.reader, BM25(), collection, stems("alpha"), "stem")
    assert [u.unit_id for u in after_delete] == [unit_id(store, kept, 1)]
    # N = 1, df = 1, tf = 1, length = average = 2 -> ln(4/3) / 2.2
    assert after_delete[0].score == pytest.approx(0.28768207245178085 / 2.2, abs=TOLERANCE)

    writer.upsert_document(collection, "a", document([unit(1, body="delta epsilon")]), ANALYZER)
    assert rank_terms(store.reader, BM25(), collection, stems("alpha"), "stem") == []
    assert len(rank_terms(store.reader, BM25(), collection, stems("delta"), "stem")) == 1


def test_scores_are_per_collection_and_inputs_are_safe(store: IndexStore) -> None:
    repo = store.repository
    first, second = repo.add_collection("first").id, repo.add_collection("second").id
    writer = store.writer(PARSER_VERSIONS)
    writer.upsert_document(first, "h", document([unit(1, body="shared word")]), ANALYZER)
    writer.upsert_document(second, "h", document([unit(1, body="shared word")]), ANALYZER)
    writer.upsert_document(second, "i", document([unit(1, body="other text")]), ANALYZER)

    only = rank_terms(store.reader, BM25(), first, stems("shared"), "stem")
    both = rank_terms(store.reader, BM25(), second, stems("shared"), "stem")
    # first: N=1, df=1 -> ln(4/3); second: N=2, df=1 -> ln 2. Same tf and length ratio.
    assert only[0].terms[0].idf == pytest.approx(0.28768207245178085, abs=TOLERANCE)
    assert both[0].terms[0].idf == pytest.approx(0.6931471805599453, abs=TOLERANCE)

    assert rank_terms(store.reader, BM25(), first, [], "stem") == []
    assert rank_terms(store.reader, BM25(), first, ["", "absent"], "stem") == []
    empty = repo.add_collection("empty").id
    assert rank_terms(store.reader, BM25F(), empty, stems("shared"), "stem") == []


def test_every_reader_field_name_is_a_known_field(store: IndexStore) -> None:
    """The ranker's field set and the index's field set stay in step."""
    from slidefind.index.reader import ALL_FIELDS as INDEX_FIELDS
    from slidefind.ranking.bm25f import ALL_FIELDS as RANKING_FIELDS

    fields: tuple[FieldName, ...] = INDEX_FIELDS
    assert set(fields) == set(RANKING_FIELDS)
