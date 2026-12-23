"""SPEC security rules, error responses, OpenAPI and the static web files.

SPEC: bind to 127.0.0.1 (tests/unit/test_api_app.py), check the Host header,
send no permissive CORS headers, serve files only by document ID, and
resolve paths to confirm they remain inside the registered root (including
symlinks).
"""

import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from slidefind.api.dependencies import Services
from slidefind.api.errors import INTERNAL_MESSAGE, STORAGE_MESSAGE
from slidefind.index import IndexStore, StorageError
from tests.integration.api_support import (
    api_client,
    copy_fixtures,
    error_of,
    index_folder,
    make_dir_link,
    register,
    wait_for_job,
)
from tests.integration.indexing_support import can_symlink


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "index.db"


@pytest.fixture
def client(db: Path) -> Iterator[TestClient]:
    with api_client(db) as started:
        yield started


def logged_exception(record: logging.LogRecord) -> BaseException:
    assert isinstance(record.exc_info, tuple) and record.exc_info[1] is not None
    return record.exc_info[1]


def services_of(client: TestClient) -> Services:
    services = client.app.state.services  # type: ignore[attr-defined]
    assert isinstance(services, Services)
    return services


# --- Host header -------------------------------------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8000", "localhost", "LOCALHOST:8000"])
def test_local_host_headers_are_accepted(client: TestClient, host: str) -> None:
    assert client.get("/api/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "127.0.0.1.evil.example", "localhost.evil.example:8000", "", "[::1]"]
)
def test_other_host_headers_are_rejected(client: TestClient, host: str) -> None:
    for method, path in (("GET", "/api/health"), ("GET", "/api/collections"), ("GET", "/")):
        response = client.request(method, path, headers={"host": host})
        assert error_of(response) == (400, "invalid_host"), (host, path)
    rejected = client.post("/api/collections", json={"root": "/"}, headers={"host": host})
    assert error_of(rejected) == (400, "invalid_host")
    assert client.get("/api/collections").json() == []  # nothing was registered


# --- CORS ----------------------------------------------------------------------------


def test_no_cors_headers_are_sent(client: TestClient) -> None:
    origin = {"origin": "http://evil.example"}
    simple = client.get("/api/health", headers=origin)
    assert simple.status_code == 200
    preflight = client.options(
        "/api/collections",
        headers=origin | {"access-control-request-method": "POST"},
    )
    assert error_of(preflight) == (405, "method_not_allowed")
    for response in (simple, preflight):
        assert not [h for h in response.headers if h.lower().startswith("access-control-")]


# --- source files stay inside the root ----------------------------------------------


def test_file_rows_pointing_outside_the_root_are_never_served(
    client: TestClient, db: Path, tmp_path: Path
) -> None:
    library = copy_fixtures(tmp_path / "library", "sample.pdf")
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF-1.4 secret outside the root")
    collection_id, _ = index_folder(client, library)
    with IndexStore.open(db) as store:  # a hostile row, as if the index had been tampered with
        for hostile in ("../secret.pdf", str(secret), "sub/../../secret.pdf"):
            store.repository.put_file(
                collection_id, hostile, size=1, mtime_ns=1, status="indexed", document_id=1
            )
        paths = store.repository.document_paths([1])[1]
    assert paths[0] != "sample.pdf"  # a hostile path is tried first

    served = client.get("/api/documents/1/file")
    assert served.status_code == 200
    assert served.content == (library / "sample.pdf").read_bytes()
    (library / "sample.pdf").unlink()
    refused = client.get("/api/documents/1/file")
    assert error_of(refused) == (404, "file_unavailable")
    assert b"secret" not in refused.content


def test_symlinks_out_of_the_root_are_never_served(
    client: TestClient, db: Path, tmp_path: Path
) -> None:
    if not can_symlink(tmp_path):
        pytest.skip("symlinks are not available on this system")
    library = copy_fixtures(tmp_path / "library", "sample.pdf")
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF-1.4 secret outside the root")
    collection_id, _ = index_folder(client, library)
    (library / "link.pdf").symlink_to(secret)
    with IndexStore.open(db) as store:
        store.repository.put_file(
            collection_id, "link.pdf", size=1, mtime_ns=1, status="indexed", document_id=1
        )
    (library / "sample.pdf").unlink()
    response = client.get("/api/documents/1/file")
    assert error_of(response) == (404, "file_unavailable")


def test_directory_links_out_of_the_root_are_never_served(
    client: TestClient, db: Path, tmp_path: Path
) -> None:
    library = copy_fixtures(tmp_path / "library", "sample.pdf")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.pdf").write_bytes(b"%PDF-1.4 secret outside the root")
    collection_id, _ = index_folder(client, library)
    make_dir_link(library / "escape", outside)  # a junction on Windows
    with IndexStore.open(db) as store:
        store.repository.put_file(
            collection_id, "escape/secret.pdf", size=1, mtime_ns=1, status="indexed", document_id=1
        )
        assert store.repository.document_paths([1])[1] == ["escape/secret.pdf", "sample.pdf"]
    served = client.get("/api/documents/1/file")
    assert served.content == (library / "sample.pdf").read_bytes()
    (library / "sample.pdf").unlink()
    refused = client.get("/api/documents/1/file")
    assert error_of(refused) == (404, "file_unavailable")
    assert b"secret" not in refused.content


def test_a_root_replaced_by_a_link_is_not_followed(client: TestClient, tmp_path: Path) -> None:
    library = copy_fixtures(tmp_path / "library", "sample.pdf")
    index_folder(client, library)
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "sample.pdf").write_bytes(b"%PDF-1.4 decoy")
    library.rename(tmp_path / "moved-away")
    make_dir_link(library, decoy)  # the registered path now leads elsewhere
    response = client.get("/api/documents/1/file")
    assert error_of(response) == (404, "file_unavailable")
    assert b"decoy" not in response.content


def test_files_are_only_reachable_by_document_id(client: TestClient, tmp_path: Path) -> None:
    library = copy_fixtures(tmp_path / "library", "sample.pdf")
    index_folder(client, library)
    for path in ("/api/file", "/api/files/sample.pdf", "/api/documents/1/file/sample.pdf"):
        assert error_of(client.get(path)) == (404, "not_found"), path
    other = tmp_path / "other.txt"
    other.write_text("not for the client", encoding="utf-8")
    response = client.get("/api/documents/1/file", params={"path": str(other)})
    assert response.status_code == 200  # the parameter is ignored
    assert response.content == (library / "sample.pdf").read_bytes()


def test_range_requests_and_range_errors(client: TestClient, tmp_path: Path) -> None:
    library = copy_fixtures(tmp_path / "library", "sample.pdf")
    index_folder(client, library)
    data = (library / "sample.pdf").read_bytes()
    partial = client.get("/api/documents/1/file", headers={"range": "bytes=0-9"})
    assert partial.status_code == 206
    assert partial.content == data[:10]
    assert partial.headers["content-range"] == f"bytes 0-9/{len(data)}"
    for bad in ("bytes=abc", "items=0-1", "bytes=5-2", "nonsense"):
        response = client.get("/api/documents/1/file", headers={"range": bad})
        assert error_of(response) == (400, "invalid_range"), bad
        assert response.headers["content-type"] == "application/json"
    beyond = client.get("/api/documents/1/file", headers={"range": f"bytes={len(data) + 10}-"})
    assert error_of(beyond) == (416, "range_not_satisfiable")
    assert beyond.headers["content-range"] == f"bytes */{len(data)}"


# --- cross-site writes -----------------------------------------------------------------


def test_cross_site_writes_are_refused(client: TestClient, tmp_path: Path) -> None:
    folder = copy_fixtures(tmp_path / "library", "sample.pdf")
    evil = {"origin": "https://evil.example"}
    refused = client.post("/api/collections", json={"root": str(folder)}, headers=evil)
    assert error_of(refused) == (403, "cross_origin")
    assert client.get("/api/collections").json() == []

    collection_id = register(client, folder)
    for headers in (
        evil,
        {"origin": "http://127.0.0.1:9999"},  # another local port is another origin
        {"origin": "https://127.0.0.1"},
        {"origin": "null"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
    ):
        response = client.post(f"/api/collections/{collection_id}/index", headers=headers)
        assert error_of(response) == (403, "cross_origin"), headers
    assert error_of(client.get("/api/jobs/1")) == (404, "not_found")  # no job was started
    # Reads are not blocked; without CORS headers the page cannot read them.
    read = client.get("/api/collections", headers=evil)
    assert read.status_code == 200
    assert "access-control-allow-origin" not in read.headers


def test_same_origin_and_non_browser_writes_are_allowed(client: TestClient, tmp_path: Path) -> None:
    folder = copy_fixtures(tmp_path / "library", "sample.pdf")
    created = client.post(
        "/api/collections", json={"root": str(folder)}, headers={"origin": "http://127.0.0.1"}
    )
    assert created.status_code == 201
    collection_id = created.json()["id"]
    for headers in (
        {"sec-fetch-site": "same-origin"},
        {"sec-fetch-site": "none"},  # typed into the address bar
        {"origin": "http://localhost:8000", "host": "localhost:8000"},
        {},  # curl and scripts send neither header
    ):
        response = client.post(f"/api/collections/{collection_id}/index", headers=headers)
        assert response.status_code == 202, headers
        assert wait_for_job(client, response.json()["id"])["state"] == "completed"


# --- error responses never leak internals -------------------------------------------


def test_storage_errors_are_generic_and_logged(
    db: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Raw sqlite3 errors go through the catch-all handler, which Starlette's
    # TestClient re-raises unless told not to.
    with api_client(db, raise_server_exceptions=False) as client:
        services = services_of(client)

        def broken_store() -> IndexStore:
            raise StorageError(f"cannot open index database {db}: disk I/O error")

        monkeypatch.setattr(services, "open_store", broken_store)
        with caplog.at_level(logging.ERROR, logger="slidefind.api"):
            response = client.get("/api/collections")
        assert error_of(response) == (500, "storage_error")
        assert response.json()["error"]["message"] == STORAGE_MESSAGE
        assert str(db) not in response.text and "disk I/O" not in response.text
        logged = [r for r in caplog.records if r.name == "slidefind.api" and r.exc_info]
        assert len(logged) == 1
        assert "disk I/O error" in str(logged_exception(logged[0]))

        def locked_store() -> IndexStore:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(services, "open_store", locked_store)
        locked = client.get("/api/collections/1")
        assert error_of(locked) == (500, "storage_error")
        assert "locked" not in locked.text


def test_unexpected_errors_are_generic_and_logged(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with api_client(db, raise_server_exceptions=False) as client:
        collection_id, _ = index_folder(client, copy_fixtures(tmp_path / "lib", "sample.pdf"))

        def exploding_service(store: IndexStore) -> None:
            raise RuntimeError("secret internal detail at C:\\private\\thing")

        monkeypatch.setattr(services_of(client), "search_service", exploding_service)
        with caplog.at_level(logging.ERROR, logger="slidefind.api"):
            response = client.get("/api/search", params={"collection_id": collection_id, "q": "x"})
        assert error_of(response) == (500, "internal_error")
        assert response.json()["error"]["message"] == INTERNAL_MESSAGE
        assert "secret" not in response.text and "Traceback" not in response.text
        logged = [r for r in caplog.records if r.name == "slidefind.api"]
        assert len(logged) == 1
        assert "secret internal detail" in str(logged_exception(logged[0]))


def test_unknown_routes_and_methods(client: TestClient) -> None:
    assert error_of(client.get("/api/nothing-here")) == (404, "not_found")
    assert error_of(client.delete("/api/collections")) == (405, "method_not_allowed")
    assert error_of(client.put("/api/health")) == (405, "method_not_allowed")


def test_responses_do_not_reveal_the_database_path(client: TestClient, db: Path) -> None:
    for path in ("/api/health", "/api/collections", "/api/collections/5", "/api/openapi.json"):
        assert str(db) not in client.get(path).text
        assert db.name not in client.get(path).text


# --- OpenAPI -----------------------------------------------------------------------


def test_openapi_document(client: TestClient) -> None:
    response = client.get("/api/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert spec["info"]["title"] == "SlideFind API"
    assert set(spec["paths"]) == {
        "/api/health",
        "/api/collections",
        "/api/collections/{collection_id}",
        "/api/collections/{collection_id}/index",
        "/api/jobs/{job_id}",
        "/api/jobs/{job_id}/report",
        "/api/search",
        "/api/documents/{document_id}",
        "/api/documents/{document_id}/units/{unit_number}",
        "/api/documents/{document_id}/file",
    }
    operations = {
        (path, method): operation
        for path, methods in spec["paths"].items()
        for method, operation in methods.items()
    }
    assert all(op.get("summary") for op in operations.values())
    assert set(operations[("/api/search", "get")]["responses"]) == {
        "200",
        "400",
        "404",
        "422",
        "500",
    }
    assert set(operations[("/api/collections", "post")]["responses"]) == {
        "201",
        "400",
        "403",
        "409",
        "422",
        "500",
    }
    assert set(operations[("/api/collections/{collection_id}/index", "post")]["responses"]) == {
        "202",
        "403",
        "404",
        "409",
        "422",
        "500",
    }
    assert set(operations[("/api/documents/{document_id}/file", "get")]["responses"]) == {
        "200",
        "400",
        "404",
        "416",
        "422",
        "500",
    }
    error_ref = {"$ref": "#/components/schemas/ErrorResponse"}
    not_found = operations[("/api/jobs/{job_id}", "get")]["responses"]["404"]
    assert not_found["content"]["application/json"]["schema"] == error_ref
    search_params = {p["name"] for p in operations[("/api/search", "get")]["parameters"]}
    assert search_params == {"collection_id", "q", "type", "name", "limit", "offset"}
    schemas = spec["components"]["schemas"]
    assert {"SearchHitsResponse", "SearchHit", "JobReportResponse", "ErrorResponse"} <= set(
        schemas
    )


def test_swagger_ui(client: TestClient) -> None:
    response = client.get("/api/docs")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "swagger-ui" in response.text
    assert "/api/openapi.json" in response.text
    assert error_of(client.get("/docs")) == (404, "not_found")
    assert error_of(client.get("/redoc")) == (404, "not_found")


# --- static web files ----------------------------------------------------------------


def test_web_files_are_served_from_the_web_folder_only(db: Path, tmp_path: Path) -> None:
    web = tmp_path / "web"
    (web / "sub").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>SlideFind</title>", encoding="utf-8")
    (web / "app.js").write_text("console.log('ok');", encoding="utf-8")
    (web / "style.css").write_text("body{}", encoding="utf-8")
    (web / "secret.py").write_text("TOKEN = 1", encoding="utf-8")
    (web / "sub" / "x.js").write_text("nested", encoding="utf-8")
    (tmp_path / "outside.js").write_text("outside", encoding="utf-8")
    with api_client(db, web_dir=web) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert page.headers["content-type"] == "text/html; charset=utf-8"
        assert page.text == "<!doctype html><title>SlideFind</title>"
        script = client.get("/app.js")
        assert (script.status_code, script.headers["content-type"]) == (
            200,
            "text/javascript; charset=utf-8",
        )
        assert client.get("/style.css").headers["content-type"] == "text/css; charset=utf-8"
        for path in (
            "/secret.py",
            "/sub/x.js",
            "/..%2Foutside.js",
            "/%2E%2E/outside.js",
            "/.hidden.js",
            "/index.html%00.js",
        ):
            assert error_of(client.get(path)) == (404, "not_found"), path


def test_packaged_web_folder_does_not_expose_python_files(client: TestClient) -> None:
    for path in ("/__init__.py", "/__pycache__", "/__init__.pyc"):
        assert error_of(client.get(path)) == (404, "not_found"), path
