"""Health, collections and indexing jobs through the HTTP API."""

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from slidefind.parsing import ParserRegistry
from tests.integration.api_support import (
    GatedRegistry,
    api_client,
    copy_fixtures,
    error_of,
    index_folder,
    register,
    search,
    start_job,
    wait_for_job,
)
from tests.integration.indexing_support import pdf

CORRUPT_ERROR = (
    "corrupt.pdf: 'corrupt.pdf' is not a valid PDF file; its content looks like unrecognised data"
)


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with api_client(tmp_path / "index.db") as started:
        yield started


@pytest.fixture
def library(tmp_path: Path) -> Path:
    return copy_fixtures(tmp_path / "library")


# --- health ----------------------------------------------------------------------


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


# --- collections -------------------------------------------------------------------


def test_create_get_and_list_collections(client: TestClient, tmp_path: Path) -> None:
    first = (tmp_path / "a").resolve()
    second = (tmp_path / "b").resolve()
    first.mkdir()
    second.mkdir()
    assert client.get("/api/collections").json() == []

    response = client.post("/api/collections", json={"root": str(first)})
    assert response.status_code == 201
    assert response.json() == {"id": 1, "root": str(first)}
    assert response.headers["location"] == "/api/collections/1"
    assert client.post("/api/collections", json={"root": str(second)}).json()["id"] == 2

    assert client.get("/api/collections/2").json() == {"id": 2, "root": str(second)}
    assert client.get("/api/collections").json() == [
        {"id": 1, "root": str(first)},
        {"id": 2, "root": str(second)},
    ]


def test_roots_are_stored_resolved_and_registered_once(client: TestClient, tmp_path: Path) -> None:
    folder = tmp_path / "lib"
    (folder / "sub").mkdir(parents=True)
    spelled = folder / "sub" / ".."
    response = client.post("/api/collections", json={"root": str(spelled)})
    assert response.status_code == 201
    assert response.json()["root"] == str(folder.resolve())

    again = client.post("/api/collections", json={"root": str(folder)})
    assert error_of(again) == (409, "already_registered")
    assert again.json()["error"]["message"] == "this folder is already collection 1"
    assert len(client.get("/api/collections").json()) == 1


def test_unknown_collection(client: TestClient) -> None:
    response = client.get("/api/collections/42")
    assert error_of(response) == (404, "not_found")
    assert response.json()["error"]["message"] == "collection 42 does not exist"
    assert error_of(client.get("/api/collections/0")) == (422, "invalid_request")
    assert error_of(client.get("/api/collections/abc")) == (422, "invalid_request")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({}, (422, "invalid_request")),  # root missing
        ({"root": ""}, (422, "invalid_request")),
        ({"root": "   "}, (422, "invalid_request")),
        ({"root": 5}, (422, "invalid_request")),  # not a string
        ({"root": None}, (422, "invalid_request")),
        ({"root": "/x", "name": "extra"}, (422, "invalid_request")),  # unknown field
        ({"root": "relative/folder"}, (400, "invalid_root")),
        ({"root": "bad\x00path"}, (400, "invalid_root")),
    ],
)
def test_invalid_collection_bodies(
    client: TestClient, body: dict[str, object], expected: tuple[int, str]
) -> None:
    assert error_of(client.post("/api/collections", json=body)) == expected
    assert client.get("/api/collections").json() == []


def test_invalid_collection_folders(client: TestClient, tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    a_file = tmp_path / "file.pdf"
    a_file.write_bytes(b"%PDF")
    too_long = str(tmp_path / ("x" * 4097))
    for root, expected in (
        (str(missing), (400, "invalid_root")),
        (str(a_file), (400, "invalid_root")),
        (str(tmp_path / "bad\x00name"), (400, "invalid_root")),
        (too_long, (422, "invalid_request")),
    ):
        assert error_of(client.post("/api/collections", json={"root": root})) == expected, root
    malformed = client.post(
        "/api/collections", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert error_of(malformed) == (422, "invalid_request")
    assert client.get("/api/collections").json() == []


# --- indexing jobs -----------------------------------------------------------------


def test_start_index_and_completed_job(client: TestClient, library: Path) -> None:
    collection_id = register(client, library)
    response = client.post(f"/api/collections/{collection_id}/index")
    assert response.status_code == 202
    job = response.json()
    assert job == {
        "id": 1,
        "state": "pending",
        "total": 0,
        "done": 0,
        "skipped": 0,
        "failed": 0,
        "errors": [],
    }
    assert response.headers["location"] == "/api/jobs/1"

    final = wait_for_job(client, 1)
    assert final == {
        "id": 1,
        "state": "completed",
        "total": 4,
        "done": 4,
        "skipped": 0,
        "failed": 1,
        "errors": [CORRUPT_ERROR],
    }
    report = client.get("/api/jobs/1/report").json()
    assert {k: report[k] for k in ("finished", "collection_id", "full", "complete")} == {
        "finished": True,
        "collection_id": collection_id,
        "full": False,
        "complete": True,
    }
    counts = ("indexed", "relinked", "duplicates", "unsupported", "removed", "documents_deleted")
    assert {k: report[k] for k in counts} == {
        "indexed": 2,
        "relinked": 1,
        "duplicates": 1,
        "unsupported": 0,
        "removed": 0,
        "documents_deleted": 0,
    }
    assert report["current"] is None
    assert report["issues"] == [
        {
            "path": "corrupt.pdf",
            "kind": "parse_error",
            "message": CORRUPT_ERROR.removeprefix("corrupt.pdf: "),
        }
    ]
    assert report["created_at"] and report["finished_at"]


def test_incremental_and_full_runs(client: TestClient, library: Path) -> None:
    collection_id, _ = index_folder(client, library)
    second = wait_for_job(client, start_job(client, collection_id))
    assert (second["state"], second["total"], second["skipped"], second["failed"]) == (
        "completed",
        4,
        3,
        1,
    )
    assert second["errors"] == [
        "corrupt.pdf: unchanged since it last failed: "
        + CORRUPT_ERROR.removeprefix("corrupt.pdf: ")
    ]
    full_id = start_job(client, collection_id, full=True)
    full = wait_for_job(client, full_id)
    report = client.get(f"/api/jobs/{full_id}/report").json()
    assert (full["skipped"], report["full"], report["indexed"], report["relinked"]) == (
        0,
        True,
        2,
        1,
    )


def test_running_job_and_conflicts(tmp_path: Path) -> None:
    folder = tmp_path / "lib"
    pdf(folder / "a.pdf", "gated content")
    other = tmp_path / "other"
    other.mkdir()
    registry = GatedRegistry()
    with api_client(tmp_path / "index.db", registry_factory=lambda: registry) as client:
        collection_id = register(client, folder)
        other_id = register(client, other)
        job_id = start_job(client, collection_id)
        assert registry.entered.wait(30)

        running = client.get(f"/api/jobs/{job_id}").json()
        assert (running["state"], running["total"], running["done"]) == ("running", 1, 0)
        report = client.get(f"/api/jobs/{job_id}/report").json()
        assert (report["finished"], report["current"], report["finished_at"]) == (
            False,
            "a.pdf",
            None,
        )

        for target in (collection_id, other_id):  # one job at a time, for any collection
            conflict = client.post(f"/api/collections/{target}/index")
            assert error_of(conflict) == (409, "job_conflict")
            assert conflict.json()["error"]["message"] == (
                f"indexing job {job_id} is already running"
            )

        registry.release()
        done = wait_for_job(client, job_id)
        assert (done["state"], done["done"], done["failed"]) == ("completed", 1, 0)
        assert client.get(f"/api/jobs/{job_id}/report").json()["indexed"] == 1
        next_id = start_job(client, other_id)  # free again
        assert next_id == job_id + 1
        assert wait_for_job(client, next_id)["state"] == "completed"


def test_failed_job(tmp_path: Path) -> None:
    folder = tmp_path / "lib"
    pdf(folder / "a.pdf", "never indexed")

    def broken_registry() -> ParserRegistry:
        raise RuntimeError("parser setup exploded")

    with api_client(tmp_path / "index.db", registry_factory=broken_registry) as client:
        collection_id = register(client, folder)
        job = wait_for_job(client, start_job(client, collection_id))
        assert (job["state"], job["total"], job["done"]) == ("failed", 0, 0)
        assert job["errors"] == [".: indexing failed: RuntimeError: parser setup exploded"]
        report = client.get(f"/api/jobs/{job['id']}/report").json()
        assert (report["state"], report["finished"]) == ("failed", True)
        assert report["finished_at"] is not None
        assert search(client, collection_id, "indexed")["total"] == 0


def test_indexing_errors(client: TestClient, tmp_path: Path) -> None:
    assert error_of(client.post("/api/collections/9/index")) == (404, "not_found")
    assert error_of(client.post("/api/collections/0/index")) == (422, "invalid_request")
    assert error_of(client.post("/api/collections/1/index", params={"full": "maybe"})) == (
        422,
        "invalid_request",
    )

    folder = tmp_path / "vanishing"
    folder.mkdir()
    collection_id = register(client, folder)
    folder.rmdir()
    response = client.post(f"/api/collections/{collection_id}/index")
    assert error_of(response) == (409, "root_unavailable")
    assert str(folder) not in response.text


def test_unknown_jobs(client: TestClient) -> None:
    for path in ("/api/jobs/1", "/api/jobs/1/report"):
        response = client.get(path)
        assert error_of(response) == (404, "not_found")
        assert response.json()["error"]["message"] == "job 1 does not exist"
    assert error_of(client.get("/api/jobs/0")) == (422, "invalid_request")


def test_index_survives_restart_and_jobs_do_not(tmp_path: Path) -> None:
    library = copy_fixtures(tmp_path / "library")
    db = tmp_path / "index.db"
    with api_client(db) as client:
        collection_id, _ = index_folder(client, library)
        before = search(client, collection_id, "dijkstra")
    with api_client(db) as client:
        assert client.get("/api/collections").json() == [
            {"id": collection_id, "root": str(library.resolve())}
        ]
        after = search(client, collection_id, "dijkstra")
        assert [(r["document_id"], r["unit_number"], r["score"]) for r in after["results"]] == [
            (r["document_id"], r["unit_number"], r["score"]) for r in before["results"]
        ]
        assert error_of(client.get("/api/jobs/1")) == (404, "not_found")  # jobs are in memory


def test_moving_the_folder_contents_and_reindexing(client: TestClient, tmp_path: Path) -> None:
    library = copy_fixtures(tmp_path / "library", "sample.pdf", "sample.pptx")
    collection_id, _ = index_folder(client, library)
    assert search(client, collection_id, '"priority queue"')["total"] == 1
    (library / "sample.pptx").unlink()
    shutil.copy(library / "sample.pdf", library / "renamed.pdf")
    (library / "sample.pdf").unlink()
    job = wait_for_job(client, start_job(client, collection_id))
    assert job["state"] == "completed"
    assert search(client, collection_id, '"priority queue"')["total"] == 0
    assert [r["paths"] for r in search(client, collection_id, "C++")["results"]] == [
        ["renamed.pdf"]
    ]
