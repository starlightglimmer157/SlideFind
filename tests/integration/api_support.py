"""Helpers for the API tests: app construction, fixture folders and job polling.

Every app gets its own temporary database. Requests use the base URL
http://127.0.0.1 so they pass the Host header check like a local browser.
"""

import shutil
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from slidefind.api import Settings, create_app
from slidefind.models import ParsedDocument
from slidefind.parsing import ParserRegistry, PdfParser, PptxParser

FIXTURES = Path(__file__).parents[1] / "fixtures"
BASE_URL = "http://127.0.0.1"
ALL_FIXTURES = ("sample.pdf", "sample.pptx", "sample-duplicate.pdf", "corrupt.pdf")
FINISHED = ("completed", "failed")


@contextmanager
def api_client(
    db_path: Path, *, raise_server_exceptions: bool = True, **app_options: Any
) -> Iterator[TestClient]:
    """A started app (lifespan run) on ``db_path``."""
    web_dir = app_options.pop("web_dir", None)
    settings = Settings(db_path=db_path, **({"web_dir": web_dir} if web_dir else {}))
    app = create_app(settings, **app_options)
    with TestClient(
        app, base_url=BASE_URL, raise_server_exceptions=raise_server_exceptions
    ) as client:
        yield client


def copy_fixtures(folder: Path, *names: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names or ALL_FIXTURES:
        shutil.copy(FIXTURES / name, folder / name)
    return folder


def register(client: TestClient, folder: Path) -> int:
    response = client.post("/api/collections", json={"root": str(folder)})
    assert response.status_code == 201, response.text
    collection_id: int = response.json()["id"]
    return collection_id


def start_job(client: TestClient, collection_id: int, *, full: bool = False) -> int:
    params = {"full": "true"} if full else {}
    response = client.post(f"/api/collections/{collection_id}/index", params=params)
    assert response.status_code == 202, response.text
    job_id: int = response.json()["id"]
    return job_id


def wait_for_job(client: TestClient, job_id: int, timeout: float = 30.0) -> dict[str, Any]:
    """Poll GET /api/jobs/{id} until the job finishes; return the final job."""
    deadline = time.monotonic() + timeout
    while True:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        if job["state"] in FINISHED:
            return job
        assert time.monotonic() < deadline, f"job {job_id} did not finish: {job}"
        time.sleep(0.02)


def index_folder(client: TestClient, folder: Path) -> tuple[int, dict[str, Any]]:
    """Register ``folder``, index it and wait. Returns (collection id, final job)."""
    collection_id = register(client, folder)
    job = wait_for_job(client, start_job(client, collection_id))
    assert job["state"] == "completed", job
    return collection_id, job


def search(client: TestClient, collection_id: int, q: str, **params: Any) -> dict[str, Any]:
    response = client.get("/api/search", params={"collection_id": collection_id, "q": q, **params})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def spec_view(body: dict[str, Any]) -> dict[str, Any]:
    """The SPEC SearchResponse inside an API search body: drops the two
    additive fields (``document_title`` and ``snippet.field``) and ``took_ms``."""
    results = []
    for result in body["results"]:
        trimmed = {k: v for k, v in result.items() if k != "document_title"}
        trimmed["snippet"] = {k: v for k, v in result["snippet"].items() if k != "field"}
        results.append(trimmed)
    return {"total": body["total"], "results": results}


def error_of(response: Any) -> tuple[int, str]:
    """(status, error code) of an error response, checking the error shape."""
    body = response.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) == {"code", "message"}, body
    assert body["error"]["message"], body
    return response.status_code, body["error"]["code"]


def make_dir_link(link: Path, target: Path) -> None:
    """A directory link that needs no special privilege: a junction on Windows,
    a symlink elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


class GatedRegistry(ParserRegistry):
    """The real parsers, but parse() waits for ``release()`` so a job stays running."""

    def __init__(self) -> None:
        super().__init__([PdfParser(), PptxParser()])
        self.entered = threading.Event()
        self._gate = threading.Event()

    def parse(self, path: Path) -> ParsedDocument:
        self.entered.set()
        if not self._gate.wait(30):
            raise TimeoutError("the test never released the parser")
        return super().parse(path)

    def release(self) -> None:
        self._gate.set()
