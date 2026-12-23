import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

import slidefind.index.writer as writer_module
from slidefind.index import (
    IndexStore,
    NotFoundError,
    SqliteIndexReader,
    SqliteIndexWriter,
    make_fingerprint,
)
from slidefind.models import CorpusStats, IndexReader, IndexWriter, ParsedUnit, Posting
from tests.unit.index_support import (
    NO_ORPHANS,
    PARSER_VERSIONS,
    FakeAnalyzer,
    counts,
    document,
    orphans,
    unit,
)

ANALYZER = FakeAnalyzer()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[IndexStore]:
    with IndexStore.open(tmp_path / "index.db") as opened:
        yield opened


@pytest.fixture
def writer(store: IndexStore) -> SqliteIndexWriter:
    return store.writer(PARSER_VERSIONS)


@pytest.fixture
def collection_id(store: IndexStore) -> int:
    return store.repository.add_collection("C:/docs").id


def unit_ids(store: IndexStore, document_id: int) -> list[int]:
    rows = store._connection.execute(
        "SELECT id FROM units WHERE document_id = ? ORDER BY id", (document_id,)
    )
    return [row[0] for row in rows]


# --- postings, spaces and fields ----------------------------------------------


def test_postings_in_exact_and_stem_space(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    doc_id = writer.upsert_document(
        collection_id, "h1", document([unit(1, body="Graphs graph trees graphs")]), ANALYZER
    )
    (u1,) = unit_ids(store, doc_id)
    reader = store.reader

    assert reader.postings(collection_id, "graphs", "exact") == [Posting(u1, "body", (0, 3))]
    assert reader.postings(collection_id, "graph", "exact") == [Posting(u1, "body", (1,))]
    # Stem space: "graphs" and "graph" both stem to "graph".
    assert reader.postings(collection_id, "graph", "stem") == [Posting(u1, "body", (0, 1, 3))]
    assert reader.postings(collection_id, "graphs", "stem") == []
    assert reader.postings(collection_id, "tree", "stem") == [Posting(u1, "body", (2,))]
    assert reader.postings(collection_id, "missing", "exact") == []


def test_each_field_has_its_own_postings_and_length(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    doc_id = writer.upsert_document(
        collection_id,
        "h1",
        document(
            [
                unit(
                    1,
                    doc_title="Algorithms Deck",
                    title="Dijkstra",
                    body="Dijkstra finds shortest paths",
                    notes="mention dijkstra twice dijkstra",
                    kind="slide",
                )
            ],
            file_type="pptx",
        ),
        ANALYZER,
    )
    (u1,) = unit_ids(store, doc_id)

    assert store.reader.postings(collection_id, "dijkstra", "exact") == [
        Posting(u1, "body", (0,)),
        Posting(u1, "notes", (1, 3)),
        Posting(u1, "title", (0,)),
    ]
    assert store.reader.field_lengths([u1]) == {
        u1: {"doc_title": 2, "title": 1, "body": 4, "notes": 4}
    }


def test_length_counts_positions_not_compound_tokens(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    doc_id = writer.upsert_document(
        collection_id, "h1", document([unit(1, body="tcp/ip stack")]), ANALYZER
    )
    (u1,) = unit_ids(store, doc_id)

    # Four tokens (tcp/ip, tcp, ip, stack) but three word positions.
    assert len(ANALYZER.analyze("tcp/ip stack")) == 4
    assert store.reader.field_lengths([u1])[u1]["body"] == 3
    assert store.reader.postings(collection_id, "tcp/ip", "exact") == [Posting(u1, "body", (0,))]
    assert store.reader.postings(collection_id, "tcp", "exact") == [Posting(u1, "body", (0,))]
    assert store.reader.postings(collection_id, "ip", "exact") == [Posting(u1, "body", (1,))]
    assert store.reader.postings(collection_id, "stack", "exact") == [Posting(u1, "body", (2,))]


def test_postings_are_ordered_by_unit_then_field(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    writer.upsert_document(
        collection_id,
        "h1",
        document([unit(n, body="x", notes="x", title="x") for n in range(1, 4)]),
        ANALYZER,
    )
    found = store.reader.postings(collection_id, "x", "exact")

    assert [(p.unit_id, p.field) for p in found] == sorted((p.unit_id, p.field) for p in found)
    assert len(found) == 9


# --- statistics ----------------------------------------------------------------


def test_stats_average_over_all_units_with_missing_fields_as_zero(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    writer.upsert_document(
        collection_id,
        "h1",
        document(
            [
                unit(1, body="a b c d", title="t1 t2"),
                unit(2),  # blank page: no fields at all
                unit(3, body="e f", notes="n"),
                unit(4, body="   "),  # stored text, zero words
            ]
        ),
        ANALYZER,
    )

    assert store.reader.stats(collection_id) == CorpusStats(
        unit_count=4,
        avg_field_len={"doc_title": 0.0, "title": 0.5, "body": 1.5, "notes": 0.25},
    )


def test_stats_of_an_empty_collection() -> None:
    with IndexStore.open(":memory:") as store:
        collection = store.repository.add_collection("empty")
        assert store.reader.stats(collection.id) == CorpusStats(
            unit_count=0,
            avg_field_len={"doc_title": 0.0, "title": 0.0, "body": 0.0, "notes": 0.0},
        )
        assert store.reader.stats(999).unit_count == 0


def test_spec_ranking_fixture_statistics(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    """SPEC fixture: D1 apple banana apple, D2 banana cherry, D3 cherry x3 date."""
    for content_hash, body in (
        ("d1", "apple banana apple"),
        ("d2", "banana cherry"),
        ("d3", "cherry cherry cherry date"),
    ):
        writer.upsert_document(
            collection_id, content_hash, document([unit(1, body=body)]), ANALYZER
        )

    stats = store.reader.stats(collection_id)
    assert stats.unit_count == 3
    assert stats.avg_field_len["body"] == 3.0
    banana = store.reader.postings(collection_id, "banana", "stem")
    assert len(banana) == 2  # df is derived from the postings
    lengths = store.reader.field_lengths([p.unit_id for p in banana])
    assert sorted(length["body"] for length in lengths.values()) == [2, 3]


def test_stats_and_postings_are_per_collection(
    store: IndexStore, writer: SqliteIndexWriter
) -> None:
    first = store.repository.add_collection("first").id
    second = store.repository.add_collection("second").id
    same = document([unit(1, body="shared words here")])
    writer.upsert_document(first, "same-hash", same, ANALYZER)
    writer.upsert_document(second, "same-hash", same, ANALYZER)
    writer.upsert_document(second, "other", document([unit(1, body="shared")]), ANALYZER)

    assert store.reader.stats(first).unit_count == 1
    assert store.reader.stats(second).unit_count == 2
    assert store.reader.stats(second).avg_field_len["body"] == 2.0
    assert len(store.reader.postings(first, "shared", "exact")) == 1
    assert len(store.reader.postings(second, "shared", "exact")) == 2
    # Terms are shared across collections: one row per (space, term).
    assert store._connection.execute(
        "SELECT COUNT(*) FROM terms WHERE term = 'shared'"
    ).fetchone() == (2,)


def test_identical_files_are_counted_once(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    doc_id = writer.upsert_document(
        collection_id, "dup", document([unit(1, body="a b"), unit(2, body="c")]), ANALYZER
    )
    repo = store.repository
    for path in ("a.pdf", "copy/a.pdf"):
        repo.put_file(
            collection_id, path, size=10, mtime_ns=1, status="indexed", document_id=doc_id
        )

    assert store.reader.stats(collection_id).unit_count == 2
    assert repo.document_paths([doc_id]) == {doc_id: ["a.pdf", "copy/a.pdf"]}


# --- field lengths ---------------------------------------------------------------


def test_field_lengths_fill_missing_fields_and_skip_unknown_units(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    doc_id = writer.upsert_document(
        collection_id, "h1", document([unit(1, body="one two"), unit(2)]), ANALYZER
    )
    u1, u2 = unit_ids(store, doc_id)

    assert store.reader.field_lengths([u2, u1, u1, 99_999]) == {
        u1: {"doc_title": 0, "title": 0, "body": 2, "notes": 0},
        u2: {"doc_title": 0, "title": 0, "body": 0, "notes": 0},
    }
    assert store.reader.field_lengths([]) == {}


def test_field_lengths_beyond_sqlite_parameter_limit(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    doc_id = writer.upsert_document(
        collection_id, "h1", document([unit(n, body="w " * n) for n in range(1, 201)]), ANALYZER
    )
    ids = unit_ids(store, doc_id)
    limit = store._connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
    requested = ids + list(range(10_000_000, 10_000_000 + limit + 5_000))

    lengths = store.reader.field_lengths(requested)

    assert len(requested) > limit
    assert sorted(lengths) == ids
    assert [lengths[i]["body"] for i in ids] == list(range(1, 201))


def test_every_batched_operation_works_under_a_tiny_parameter_limit(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    store._connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 12)
    repo = store.repository
    words = " ".join(f"word{i}" for i in range(100))
    doc_ids = [
        writer.upsert_document(
            collection_id, f"h{n}", document([unit(1, body=words), unit(2, body="x")]), ANALYZER
        )
        for n in range(30)
    ]
    for n, doc_id in enumerate(doc_ids):
        repo.put_file(
            collection_id, f"f{n}.pdf", size=1, mtime_ns=1, status="indexed", document_id=doc_id
        )
    all_units = [u for doc_id in doc_ids for u in unit_ids(store, doc_id)]

    assert len(store.reader.field_lengths(all_units)) == 60
    assert len(repo.get_units(all_units)) == 60
    assert len(repo.unit_texts(all_units)) == 60
    assert len(repo.get_documents(doc_ids)) == 30
    assert all(len(paths) == 1 for paths in repo.document_paths(doc_ids).values())
    assert repo.delete_files(collection_id, [f"f{n}.pdf" for n in range(25)]) == 25
    assert repo.delete_unreferenced_documents(collection_id) == 25
    assert store.reader.stats(collection_id).unit_count == 10
    assert orphans(store) == NO_ORPHANS


# --- frequent terms and large documents --------------------------------------------


def test_very_frequent_term(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    units = [unit(n, body="the " * 50 + f"unique{n}") for n in range(1, 2001)]
    writer.upsert_document(collection_id, "big", document(units), ANALYZER)
    writer.upsert_document(
        collection_id, "long", document([unit(1, body="the " * 20_000)]), ANALYZER
    )

    the = store.reader.postings(collection_id, "the", "exact")
    assert len(the) == 2001
    assert all(p.positions == tuple(range(50)) for p in the[:2000])
    assert the[2000].positions == tuple(range(20_000))
    assert store.reader.stats(collection_id).unit_count == 2001


# --- replace and delete -------------------------------------------------------------


def test_replace_keeps_id_and_removes_obsolete_units_postings_and_terms(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    repo = store.repository
    doc_id = writer.upsert_document(
        collection_id,
        "h1",
        document([unit(1, body="old words"), unit(2, body="obsolete page")], title="Old"),
        ANALYZER,
    )
    repo.put_file(collection_id, "a.pdf", size=1, mtime_ns=1, status="indexed", document_id=doc_id)
    old_units = unit_ids(store, doc_id)

    replaced = writer.upsert_document(
        collection_id, "h1", document([unit(1, body="new words")], title="New"), ANALYZER
    )

    assert replaced == doc_id
    new_units = unit_ids(store, doc_id)
    # Unit ids can be reused: the schema has no AUTOINCREMENT.
    assert len(old_units) == 2 and len(new_units) == 1
    assert store.repository.unit_texts(new_units) == {
        new_units[0]: {"doc_title": "", "title": "", "body": "new words", "notes": ""}
    }
    assert store.reader.postings(collection_id, "old", "exact") == []
    assert store.reader.postings(collection_id, "obsolete", "exact") == []
    assert store.reader.postings(collection_id, "word", "stem") == [
        Posting(new_units[0], "body", (1,))
    ]
    assert repo.get_document(doc_id).title == "New"
    assert repo.get_file(collection_id, "a.pdf").document_id == doc_id  # type: ignore[union-attr]
    assert counts(store)["units"] == 1
    assert orphans(store) == NO_ORPHANS
    remaining_terms = {row[0] for row in store._connection.execute("SELECT term FROM terms")}
    assert remaining_terms == {"new", "words", "word"}


def test_replace_updates_fingerprint(store: IndexStore, collection_id: int) -> None:
    doc = document([unit(1, body="x")])
    first = store.writer({"pdf": "pdf-1"}).upsert_document(collection_id, "h", doc, ANALYZER)
    assert store.repository.get_document(first).fingerprint == make_fingerprint(
        "pdf-1", ANALYZER.version
    )
    store.writer({"pdf": "pdf-2"}).upsert_document(collection_id, "h", doc, ANALYZER)
    assert store.repository.get_document(first).fingerprint == "pdf-2+fake-analyzer-1"


def test_delete_removes_everything_and_unlinks_files(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    repo = store.repository
    keep = writer.upsert_document(
        collection_id, "keep", document([unit(1, body="shared kept")]), ANALYZER
    )
    gone = writer.upsert_document(
        collection_id, "gone", document([unit(1, body="shared gone", notes="note")]), ANALYZER
    )
    repo.put_file(collection_id, "gone.pdf", size=1, mtime_ns=1, status="indexed", document_id=gone)

    writer.delete_document(gone)

    assert counts(store)["documents"] == 1
    assert repo.get_documents([gone]) == {}
    assert repo.get_file(collection_id, "gone.pdf").document_id is None  # type: ignore[union-attr]
    assert len(store.reader.postings(collection_id, "shared", "exact")) == 1
    assert store.reader.postings(collection_id, "gone", "exact") == []
    assert store.reader.postings(collection_id, "note", "exact") == []
    assert orphans(store) == NO_ORPHANS
    assert repo.count_units(keep) == 1

    writer.delete_document(gone)  # deleting again is a no-op
    writer.delete_document(123_456)
    assert counts(store)["documents"] == 1


def test_fields_given_as_empty_strings_are_not_stored(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    # The B1 parsers always fill all four fields, using "" for empty ones.
    page = ParsedUnit(
        number=1, kind="page", fields={"doc_title": "", "title": "", "body": "x y", "notes": ""}
    )
    doc_id = writer.upsert_document(collection_id, "h", document([page]), ANALYZER)
    (u1,) = unit_ids(store, doc_id)

    assert counts(store)["unit_fields"] == 1
    assert store.repository.unit_texts([u1])[u1] == {
        "doc_title": "",
        "title": "",
        "body": "x y",
        "notes": "",
    }
    assert store.reader.field_lengths([u1])[u1] == {
        "doc_title": 0,
        "title": 0,
        "body": 2,
        "notes": 0,
    }


def test_empty_document_and_empty_fields(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    empty = writer.upsert_document(collection_id, "empty", document([]), ANALYZER)
    blank = writer.upsert_document(collection_id, "blank", document([unit(1), unit(2)]), ANALYZER)

    assert store.repository.count_units(empty) == 0
    assert store.repository.count_units(blank) == 2
    assert counts(store)["unit_fields"] == 0
    assert counts(store)["postings"] == 0
    assert store.reader.stats(collection_id).unit_count == 2
    texts = store.repository.unit_texts(unit_ids(store, blank))
    assert all(
        fields == {"doc_title": "", "title": "", "body": "", "notes": ""}
        for fields in texts.values()
    )


# --- transactions and errors ---------------------------------------------------------


def test_analyzer_failure_leaves_old_version(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    writer.upsert_document(collection_id, "h1", document([unit(1, body="original")]), ANALYZER)
    before = counts(store)

    with pytest.raises(RuntimeError, match="analyzer failed"):
        writer.upsert_document(
            collection_id,
            "h1",
            document([unit(1, body="fine"), unit(2, body="boom here")]),
            FakeAnalyzer(fail_on="boom"),
        )

    assert counts(store) == before
    assert len(store.reader.postings(collection_id, "original", "exact")) == 1


def test_failure_inside_the_transaction_rolls_back_the_whole_document(
    store: IndexStore,
    writer: SqliteIndexWriter,
    collection_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc_id = writer.upsert_document(
        collection_id,
        "h1",
        document([unit(1, body="original text"), unit(2, body="two")]),
        ANALYZER,
    )
    before = counts(store)
    units_before = unit_ids(store, doc_id)

    def explode(positions: object) -> bytes:
        raise OSError("disk full")

    # Fails after the old units were deleted and new units inserted.
    monkeypatch.setattr(writer_module, "encode_positions", explode)
    with pytest.raises(OSError, match="disk full"):
        writer.upsert_document(
            collection_id, "h1", document([unit(1, body="replacement")]), ANALYZER
        )
    with pytest.raises(OSError, match="disk full"):
        writer.upsert_document(collection_id, "h2", document([unit(1, body="new")]), ANALYZER)
    monkeypatch.undo()

    assert counts(store) == before
    assert unit_ids(store, doc_id) == units_before
    assert store.repository.find_document(collection_id, "h2") is None
    assert len(store.reader.postings(collection_id, "original", "exact")) == 1
    assert store.reader.postings(collection_id, "replacement", "exact") == []
    assert not store._connection.in_transaction
    assert orphans(store) == NO_ORPHANS


def test_unknown_collection_raises_not_found_and_writes_nothing(
    store: IndexStore, writer: SqliteIndexWriter
) -> None:
    with pytest.raises(NotFoundError, match="collection 42"):
        writer.upsert_document(42, "h", document([unit(1, body="x")]), ANALYZER)
    assert counts(store)["documents"] == 0 and counts(store)["terms"] == 0


def test_unknown_field_name_is_rejected(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    bad = document([unit(1, body="x")])
    bad.units[0].fields["summary"] = "y"  # type: ignore[index]
    with pytest.raises(ValueError, match="unknown field 'summary'"):
        writer.upsert_document(collection_id, "h", bad, ANALYZER)
    assert counts(store)["documents"] == 0


def test_missing_parser_version_is_rejected(store: IndexStore, collection_id: int) -> None:
    with pytest.raises(ValueError, match="no parser version configured for file type 'pptx'"):
        store.writer({"pdf": "p"}).upsert_document(
            collection_id, "h", document([], file_type="pptx"), ANALYZER
        )


def test_metadata_and_title_round_trip(
    store: IndexStore, writer: SqliteIndexWriter, collection_id: int
) -> None:
    metadata = {"author": "Ada Lovelace", "title": "Résumé 日本語", "keywords": "a, b"}
    doc_id = writer.upsert_document(
        collection_id, "h", document([], title="Résumé 日本語", metadata=metadata), ANALYZER
    )
    record = store.repository.get_document(doc_id)
    assert record.metadata == metadata
    assert record.title == "Résumé 日本語"
    assert record.file_type == "pdf"
    assert record.content_hash == "h"


# --- protocols and boundaries ------------------------------------------------------------


def test_reader_and_writer_satisfy_the_frozen_protocols(store: IndexStore) -> None:
    reader: IndexReader = store.reader
    writer: IndexWriter = store.writer(PARSER_VERSIONS)
    assert isinstance(reader, SqliteIndexReader)
    assert isinstance(writer, SqliteIndexWriter)
