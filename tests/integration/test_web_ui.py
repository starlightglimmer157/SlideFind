"""The web UI (slidefind/web/): static checks, then the browser test suites.

The browser suites run tests/web/ui.test.js (UI behaviour with a fake API)
and tests/web/e2e.test.js (the real UI against the real API, B5 and B6) in
headless Chrome or Edge.
"""

import re
import shutil
import tomllib
from collections.abc import Iterator
from fnmatch import fnmatch
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from slidefind.api.config import default_web_dir
from slidefind.index import IndexStore
from tests.integration.api_support import api_client, copy_fixtures
from tests.integration.web_support import (
    TESTS_WEB,
    declared_tests,
    failures,
    live_server,
    require_browser,
    run_page,
)

WEB = default_web_dir()
REPO = Path(__file__).parents[2]
SCRIPTS = sorted(WEB.glob("*.js"))
ASSETS = sorted([*SCRIPTS, *WEB.glob("*.html"), *WEB.glob("*.css")])


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with api_client(tmp_path / "index.db") as started:
        yield started


# --- static checks -------------------------------------------------------------------


def test_the_ui_files_exist() -> None:
    assert {p.name for p in ASSETS} == {
        "index.html",
        "style.css",
        "app.js",
        "client.js",
        "collections.js",
        "dom.js",
        "jobs.js",
        "results.js",
        "router.js",
        "search.js",
        "store.js",
    }


def test_the_server_serves_the_ui(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"] == "text/html; charset=utf-8"
    assert '<script type="module" src="app.js"></script>' in page.text
    assert '<link rel="stylesheet" href="style.css">' in page.text
    for script in SCRIPTS:
        response = client.get(f"/{script.name}")
        assert response.status_code == 200, script.name
        assert response.headers["content-type"] == "text/javascript; charset=utf-8"
        # Byte for byte: checkouts may use CRLF or LF, and the server sends the file as stored.
        assert response.content == script.read_bytes()
    assert client.get("/style.css").headers["content-type"] == "text/css; charset=utf-8"


def test_every_imported_module_exists() -> None:
    for script in SCRIPTS:
        for target in re.findall(r'from "\./([\w.-]+)"', script.read_text(encoding="utf-8")):
            assert (WEB / target).is_file(), f"{script.name} imports missing {target}"


def test_no_html_injection_or_storage_apis() -> None:
    """SPEC (B8): app.js never uses innerHTML. Checked for every UI script."""
    forbidden = re.compile(
        r"\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|"
        r"localStorage|sessionStorage|indexedDB|document\.cookie"
    )
    for script in SCRIPTS:
        hits = forbidden.findall(script.read_text(encoding="utf-8"))
        assert hits == [], f"{script.name}: {hits}"


def test_the_ui_loads_nothing_from_the_network() -> None:
    for asset in ASSETS:
        assert not re.search(r"https?://", asset.read_text(encoding="utf-8")), asset.name


def test_client_routes_match_the_openapi_document(client: TestClient) -> None:
    source = (WEB / "client.js").read_text(encoding="utf-8")
    assert 'export const API_BASE = "/api";' in source
    routes = dict(re.findall(r'^\s+(\w+): "(/[^"]*)",$', source, flags=re.MULTILINE))
    spec = client.get("/api/openapi.json").json()["paths"]
    assert {f"/api{path}" for path in routes.values()} == set(spec)
    calls = re.findall(r'request\("(GET|POST)", ROUTES\.(\w+)', source)
    assert len(calls) == 9  # every route except the file, which is a plain link
    for method, name in calls:
        assert method.lower() in spec[f"/api{routes[name]}"], (method, name)


def test_every_element_the_scripts_look_up_exists() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'\bid="([\w-]+)"', html))
    looked_up = set(re.findall(r'\$\("([\w-]+)"\)', (WEB / "app.js").read_text(encoding="utf-8")))
    assert looked_up and looked_up <= ids, looked_up - ids
    views = set(re.findall(r'data-view="(\w+)"', html))
    assert views == {"search", "library"}


def test_the_form_controls_have_labels() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    for control_id in ("query", "filter-type", "filter-name", "filter-limit", "folder-path",
                       "collection-select", "index-after-add"):
        labelled = re.search(rf'<label[^>]*for="{control_id}"', html) or re.search(
            rf'<label[^>]*>(?:(?!</label>).)*id="{control_id}"', html, flags=re.DOTALL
        )
        assert labelled, control_id


def test_installs_include_the_ui_files() -> None:
    config = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["slidefind.web"]
    for asset in ASSETS:
        assert any(fnmatch(asset.name, pattern) for pattern in patterns), asset.name


# --- in the browser ------------------------------------------------------------------


def test_ui_suite_in_a_browser(tmp_path: Path) -> None:
    browser = require_browser()
    with live_server(tmp_path / "index.db") as (base, reports):
        url = f"{base}/__tests/run.html?suite=ui"
        report = run_page(browser, url, reports, tmp_path / "profile")
    assert failures(report) == []
    assert report["uncaught"] == []
    assert len(report["results"]) == declared_tests(TESTS_WEB / "ui.test.js") >= 30


def test_end_to_end_in_a_browser(tmp_path: Path) -> None:
    browser = require_browser()
    library = copy_fixtures(tmp_path / "library").resolve()
    db = tmp_path / "index.db"
    with live_server(db) as (base, reports):
        url = f"{base}/__tests/run.html?suite=e2e&root={quote(str(library), safe='')}"
        report = run_page(browser, url, reports, tmp_path / "profile")
    assert failures(report) == []
    assert report["uncaught"] == []
    assert len(report["results"]) == declared_tests(TESTS_WEB / "e2e.test.js") == 1
    with IndexStore.open(db) as store:  # the UI really registered and indexed the folder
        assert [c.root for c in store.repository.list_collections()] == [str(library)]
        assert store.reader.stats(1).unit_count == 4
    shutil.rmtree(tmp_path / "profile", ignore_errors=True)
