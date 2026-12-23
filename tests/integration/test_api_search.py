"""Search and documents through the HTTP API, over folders indexed by B5 via the API.

Expected values come from the committed fixtures: sample.pdf (and its
byte-identical copy) page 1 holds "Dijkstra finds shortest paths in a
weighted graph. Technical tokens: C++ TCP/IP O(n log n).", page 2 is empty;
sample.pptx slide 1 is titled "Graph Search" with "priority queue" only in
its speaker notes.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from slidefind.analysis import TextAnalyzer
from slidefind.api.schemas import SearchResponse
from slidefind.index import IndexStore
from slidefind.search import SearchService, to_api_dict
from tests.integration.api_support import (
    FIXTURES,
    GatedRegistry,
    api_client,
    copy_fixtures,
    error_of,
    index_folder,
    register,
    search,
    spec_view,
    start_job,
    wait_for_job,
)
from tests.integration.indexing_support import pdf

PDF_TEXT = (
    "Dijkstra finds shortest paths in a weighted graph. Technical tokens: C++ TCP/IP O(n log n)."
)
PPTX_SLIDE_1 = (
    "Graph Search\n\n"
    "Breadth-first search explores one level at a time.\n"
    "Algorithm\tComplexity\nDijkstra\tO(E log V)\n\n"
    "Speaker note: compare the priority queue implementations."
)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "index.db"


@pytest.fixture
def client(db: Path) -> Iterator[TestClient]:
    with api_client(db) as started:
        yield started


@pytest.fixture
def indexed(client: TestClient, tmp_path: Path) -> int:
    collection_id, _ = index_folder(client, copy_fixtures(tmp_path / "library"))
    return collection_id


def locations(body: dict[str, Any]) -> list[tuple[str, str, int]]:
    return [(r["document_name"], r["unit_kind"], r["unit_number"]) for r in body["results"]]


def highlighted(result: dict[str, Any]) -> list[str]:
    text = result["snippet"]["text"]
    return [text[start:end] for start, end in result["snippet"]["highlights"]]


def direct_b6(db: Path, collection_id: int, q: str, **options: Any) -> dict[str, Any]:
    """The same search through B6 directly, in the SPEC shape, without took_ms."""
    with IndexStore.open(db) as store:
        page = SearchService.from_store(store, TextAnalyzer()).search(collection_id, q, **options)
    payload = to_api_dict(page)
    return {"total": payload["total"], "results": payload["results"]}


# --- end to end --------------------------------------------------------------------


def test_end_to_end_register_index_search(db: Path, tmp_path: Path) -> None:
    library = copy_fixtures(tmp_path / "library")
    with api_client(db) as client:
        created = client.post("/api/collections", json={"root": str(library)})
        assert created.status_code == 201
        collection_id = created.json()["id"]
        started = client.post(f"/api/collections/{collection_id}/index")
        assert started.status_code == 202
        job = wait_for_job(client, started.json()["id"])
        assert (job["state"], job["total"], job["failed"]) == ("completed", 4, 1)

        body = search(client, collection_id, "dijkstra")
        assert body["total"] == 2
        assert locations(body) == [
            ("sample.pptx", "slide", 1),
            ("sample-duplicate.pdf", "page", 1),
        ]
        pptx, pdf_result = body["results"]
        assert (pptx["file_type"], pptx["section"], pptx["paths"]) == (
            "pptx",
            "Graph Search",
            ["sample.pptx"],
        )
        assert (pdf_result["file_type"], pdf_result["section"], pdf_result["paths"]) == (
            "pdf",
            "",
            ["sample-duplicate.pdf", "sample.pdf"],
        )
        assert highlighted(pptx) == ["Dijkstra"]
        assert highlighted(pdf_result) == ["Dijkstra"]
        assert pptx["score"] > pdf_result["score"] > 0
        SearchResponse.model_validate(spec_view(body) | {"took_ms": body["took_ms"]})
        assert spec_view(body) == direct_b6(db, collection_id, "dijkstra")


# --- result content ----------------------------------------------------------------


def test_pdf_page_result(client: TestClient, indexed: int) -> None:
    body = search(client, indexed, "C++")
    assert body["total"] == 1
    (result,) = body["results"]
    assert {k: v for k, v in result.items() if k not in ("score", "explanation", "snippet")} == {
        "document_id": 1,
        "document_name": "sample-duplicate.pdf",
        "document_title": "SlideFind PDF Fixture",
        "paths": ["sample-duplicate.pdf", "sample.pdf"],
        "file_type": "pdf",
        "unit_kind": "page",
        "unit_number": 1,
        "section": "",
    }
    assert result["snippet"] == {"text": PDF_TEXT, "highlights": [[69, 72]], "field": "body"}
    assert [t["term"] for t in result["explanation"]] == ["c++"]
    assert result["explanation"][0]["score"] == pytest.approx(result["score"])
    assert set(result["explanation"][0]) == {"term", "idf", "weighted_tf", "score"}


def test_pptx_slide_result_from_speaker_notes(client: TestClient, indexed: int) -> None:
    body = search(client, indexed, '"priority queue"')
    assert locations(body) == [("sample.pptx", "slide", 1)]
    (result,) = body["results"]
    assert (result["section"], result["document_title"]) == (
        "Graph Search",
        "SlideFind PPTX Fixture",
    )
    assert result["snippet"] == {
        "text": "Speaker note: compare the priority queue implementations.",
        "highlights": [[26, 40]],
        "field": "notes",
    }
    assert [t["term"] for t in result["explanation"]] == ["prioriti", "queue"]
    assert sum(t["score"] for t in result["explanation"]) == pytest.approx(result["score"])


def test_phrases_are_exact_and_ordered(client: TestClient, indexed: int) -> None:
    assert locations(search(client, indexed, '"graph search"')) == [("sample.pptx", "slide", 1)]
    assert search(client, indexed, '"search graph"')["total"] == 0  # wrong order
    assert locations(search(client, indexed, '"O(n log n)"')) == [
        ("sample-duplicate.pdf", "page", 1)
    ]
    assert locations(search(client, indexed, '"O(E log V)"')) == [("sample.pptx", "slide", 1)]
    both = search(client, indexed, '"graph search" "priority queue"')  # AND of phrases
    assert locations(both) == [("sample.pptx", "slide", 1)]
    assert search(client, indexed, '"graph search" "weighted graph"')["total"] == 0


def test_stem_space_for_bare_terms_and_exact_space_for_phrases(
    client: TestClient, indexed: int
) -> None:
    stemmed = search(client, indexed, "graphs")
    assert locations(stemmed) == [("sample.pptx", "slide", 1), ("sample-duplicate.pdf", "page", 1)]
    assert [highlighted(r) for r in stemmed["results"]] == [["Graph"], ["graph"]]
    assert search(client, indexed, '"graphs"')["total"] == 0  # exact: no "graphs" anywhere
    assert search(client, indexed, '"graph"')["total"] == 2


def test_limit_offset_and_total(client: TestClient, indexed: int) -> None:
    everything = search(client, indexed, "dijkstra")
    first = search(client, indexed, "dijkstra", limit=1)
    second = search(client, indexed, "dijkstra", limit=1, offset=1)
    beyond = search(client, indexed, "dijkstra", limit=1, offset=2)
    assert [b["total"] for b in (first, second, beyond)] == [2, 2, 2]
    assert first["results"] + second["results"] == everything["results"]
    assert beyond["results"] == []
    assert len(search(client, indexed, "dijkstra", limit=50)["results"]) == 2


def test_type_and_name_filters_keep_scores(client: TestClient, indexed: int) -> None:
    unfiltered = search(client, indexed, "dijkstra")["results"]
    everything = {r["file_type"]: r["score"] for r in unfiltered}
    only_pdf = search(client, indexed, "dijkstra", type="pdf")
    assert locations(only_pdf) == [("sample-duplicate.pdf", "page", 1)]
    assert only_pdf["results"][0]["score"] == everything["pdf"]
    only_pptx = search(client, indexed, "dijkstra", type="pptx")
    assert locations(only_pptx) == [("sample.pptx", "slide", 1)]
    assert only_pptx["results"][0]["score"] == everything["pptx"]
    named = search(client, indexed, "dijkstra", name="DUPLICATE")
    assert locations(named) == [("sample-duplicate.pdf", "page", 1)]
    assert search(client, indexed, "dijkstra", name="nothing-matches")["total"] == 0


def test_empty_and_no_result_queries(client: TestClient, indexed: int) -> None:
    for q in ("", "   ", "!!!", '""', '"', "zebra", '"zebra crossing"'):
        body = search(client, indexed, q)
        assert (body["total"], body["results"]) == (0, []), q


def test_invalid_search_requests(client: TestClient, indexed: int) -> None:
    base = {"collection_id": indexed, "q": "dijkstra"}
    cases: list[tuple[dict[str, Any], tuple[int, str]]] = [
        ({"q": "dijkstra"}, (422, "invalid_request")),  # collection_id missing
        ({"collection_id": indexed}, (422, "invalid_request")),  # q missing
        (base | {"collection_id": 0}, (422, "invalid_request")),
        (base | {"collection_id": "x"}, (422, "invalid_request")),
        (base | {"limit": 0}, (422, "invalid_request")),
        (base | {"limit": 51}, (422, "invalid_request")),
        (base | {"offset": -1}, (422, "invalid_request")),
        (base | {"type": "docx"}, (422, "invalid_request")),
        (base | {"name": "n" * 501}, (422, "invalid_request")),
        (base | {"q": "x" * 501}, (400, "query_too_long")),
        (base | {"collection_id": 99}, (404, "not_found")),
    ]
    for params, expected in cases:
        assert error_of(client.get("/api/search", params=params)) == expected, params
    assert search(client, indexed, "x" * 500)["total"] == 0  # the limit itself is allowed


def test_api_results_equal_direct_b6_search(db: Path, client: TestClient, indexed: int) -> None:
    queries: list[tuple[str, dict[str, Any]]] = [
        ("dijkstra", {}),
        ("graph search", {}),
        ('"priority queue"', {}),
        ("C++ TCP/IP", {}),
        ('dijkstra "shortest paths"', {}),
        ("the", {}),
        ("dijkstra", {"type": "pptx"}),
        ("dijkstra", {"name": "sample", "limit": 1, "offset": 1}),
    ]
    for q, params in queries:
        api_body = search(client, indexed, q, **params)
        options = {"file_type" if k == "type" else k: v for k, v in params.items()}
        assert spec_view(api_body) == direct_b6(db, indexed, q, **options), (q, params)


def test_search_stays_correct_after_incremental_runs(
    client: TestClient, tmp_path: Path
) -> None:
    folder = tmp_path / "lib"
    pdf(folder / "a.pdf", "alpha walrus")
    pdf(folder / "b.pdf", "beta walrus")
    collection_id, _ = index_folder(client, folder)
    names = sorted(r["document_name"] for r in search(client, collection_id, "walrus")["results"])
    assert names == ["a.pdf", "b.pdf"]
    (folder / "b.pdf").write_bytes(b"not a pdf any more")
    job = wait_for_job(client, start_job(client, collection_id))
    assert (job["state"], job["failed"]) == ("completed", 1)
    assert locations(search(client, collection_id, "walrus")) == [("a.pdf", "page", 1)]
    assert search(client, collection_id, "beta")["total"] == 0  # no stale content


def test_collections_are_searched_separately(client: TestClient, tmp_path: Path) -> None:
    first = tmp_path / "one"
    second = tmp_path / "two"
    pdf(first / "a.pdf", "shared lemur")
    pdf(second / "b.pdf", "shared otter")
    one, _ = index_folder(client, first)
    two, _ = index_folder(client, second)
    assert locations(search(client, one, "shared")) == [("a.pdf", "page", 1)]
    assert locations(search(client, two, "shared")) == [("b.pdf", "page", 1)]
    assert search(client, one, "otter")["total"] == 0


def test_search_while_an_indexing_job_is_running(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    library = copy_fixtures(tmp_path / "library")
    with api_client(db) as client:
        collection_id, _ = index_folder(client, library)
        before = spec_view(search(client, collection_id, "dijkstra"))
    registry = GatedRegistry()
    with api_client(db, registry_factory=lambda: registry) as client:
        job_id = start_job(client, collection_id, full=True)
        assert registry.entered.wait(30)  # the job holds its own connection, mid-run
        assert client.get(f"/api/jobs/{job_id}").json()["state"] == "running"
        assert spec_view(search(client, collection_id, "dijkstra")) == before
        assert client.get("/api/documents/2/units/1").json()["text"] == PPTX_SLIDE_1
        registry.release()
        assert wait_for_job(client, job_id)["state"] == "completed"
        assert spec_view(search(client, collection_id, "dijkstra")) == before


def test_registered_but_not_indexed_collection(client: TestClient, tmp_path: Path) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()
    collection_id = register(client, folder)
    body = search(client, collection_id, "anything")
    assert (body["total"], body["results"]) == (0, [])
    assert set(body) == {"total", "took_ms", "results"}


# --- documents ---------------------------------------------------------------------


def test_document_metadata(client: TestClient, indexed: int) -> None:
    response = client.get("/api/documents/1")
    assert response.status_code == 200
    body = response.json()
    assert {k: body[k] for k in ("document_id", "document_name", "paths", "file_type")} == {
        "document_id": 1,
        "document_name": "sample-duplicate.pdf",
        "paths": ["sample-duplicate.pdf", "sample.pdf"],
        "file_type": "pdf",
    }
    assert body["unit_count"] == 2
    assert body["metadata"]["title"] == "SlideFind PDF Fixture"
    deck = client.get("/api/documents/2").json()
    assert (deck["document_name"], deck["file_type"], deck["unit_count"]) == (
        "sample.pptx",
        "pptx",
        2,
    )


def test_unit_text(client: TestClient, indexed: int) -> None:
    assert client.get("/api/documents/1/units/1").json() == {
        "document_id": 1,
        "unit_kind": "page",
        "unit_number": 1,
        "text": "Dijkstra finds shortest paths in a weighted graph.\n"
        "Technical tokens: C++ TCP/IP O(n log n).",
    }
    assert client.get("/api/documents/1/units/2").json()["text"] == ""  # the empty page
    assert client.get("/api/documents/2/units/1").json() == {
        "document_id": 2,
        "unit_kind": "slide",
        "unit_number": 1,
        "text": PPTX_SLIDE_1,
    }


def test_document_errors(client: TestClient, indexed: int) -> None:
    for path in ("/api/documents/99", "/api/documents/99/units/1", "/api/documents/99/file"):
        assert error_of(client.get(path)) == (404, "not_found"), path
    missing_unit = client.get("/api/documents/2/units/3")
    assert error_of(missing_unit) == (404, "not_found")
    assert missing_unit.json()["error"]["message"] == "document 2 has no unit 3"
    assert error_of(client.get("/api/documents/2/units/0")) == (422, "invalid_request")
    assert error_of(client.get("/api/documents/x")) == (422, "invalid_request")


def test_source_files(client: TestClient, indexed: int) -> None:
    pdf_file = client.get("/api/documents/1/file")
    assert pdf_file.status_code == 200
    assert pdf_file.content == (FIXTURES / "sample.pdf").read_bytes()
    assert pdf_file.headers["content-type"] == "application/pdf"
    assert pdf_file.headers["content-disposition"] == 'inline; filename="sample-duplicate.pdf"'
    assert pdf_file.headers["x-content-type-options"] == "nosniff"

    deck = client.get("/api/documents/2/file")
    assert deck.status_code == 200
    assert deck.content == (FIXTURES / "sample.pptx").read_bytes()
    assert deck.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )
    assert deck.headers["content-disposition"] == 'attachment; filename="sample.pptx"'


def test_moved_source_file(client: TestClient, tmp_path: Path, indexed: int) -> None:
    library = tmp_path / "library"
    (library / "sample-duplicate.pdf").unlink()  # the first linked path is gone
    fallback = client.get("/api/documents/1/file")
    assert fallback.status_code == 200
    assert fallback.headers["content-disposition"] == 'inline; filename="sample.pdf"'
    (library / "sample.pdf").unlink()
    (library / "sample.pptx").rename(library / "moved.pptx")
    for document_id in (1, 2):
        response = client.get(f"/api/documents/{document_id}/file")
        assert error_of(response) == (404, "file_unavailable")
        assert str(library) not in response.text
