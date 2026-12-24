"""Run the browser test pages (tests/web/) in headless Chrome or Edge.

A real Uvicorn server runs the real app on a temporary database, plus two
routes that exist only here: ``GET /__tests/{name}`` serves the test files
and ``POST /__report`` receives the results the page posts back.
"""

import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from slidefind.api import Settings, create_app
from slidefind.api.errors import ApiError

TESTS_WEB = Path(__file__).parents[1] / "web"
BROWSER_ENV_VAR = "SLIDEFIND_BROWSER"
_TEST_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:js|html)")
_CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
    "msedge",
    "microsoft-edge",
)
_WINDOWS_PATHS = (
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
)


def find_browser() -> str | None:
    """A Chromium-based browser: $SLIDEFIND_BROWSER, then PATH, then the usual
    Windows install folders."""
    chosen = os.environ.get(BROWSER_ENV_VAR)
    if chosen:
        return chosen
    for name in _CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    if sys.platform == "win32":
        for template in _WINDOWS_PATHS:
            path = Path(os.path.expandvars(template))
            if path.is_file():
                return str(path)
    return None


def require_browser() -> str:
    """The browser to use. Skips locally without one; fails on CI, where the
    runner image has Chrome, so the browser tests cannot vanish silently."""
    browser = find_browser()
    if browser is None:
        message = f"no Chrome or Edge found (set {BROWSER_ENV_VAR})"
        if os.environ.get("CI"):
            pytest.fail(message)
        pytest.skip(message)
    return browser


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def add_test_routes(app: FastAPI, reports: "queue.Queue[dict[str, Any]]") -> None:
    @app.post("/__report", include_in_schema=False)
    async def report(request: Request) -> JSONResponse:
        reports.put(await request.json())
        return JSONResponse({"ok": True})

    @app.get("/__tests/{name}", include_in_schema=False)
    def test_file(name: str) -> FileResponse:
        path = TESTS_WEB / name
        if not _TEST_FILE.fullmatch(name) or not path.is_file():
            raise ApiError(404, "not_found", "no such test file")
        html = name.endswith(".html")
        media = "text/html; charset=utf-8" if html else "text/javascript; charset=utf-8"
        return FileResponse(path, media_type=media, headers={"Cache-Control": "no-store"})


@contextmanager
def live_server(db_path: Path) -> Iterator[tuple[str, "queue.Queue[dict[str, Any]]"]]:
    """The real app on 127.0.0.1 in a background thread. Yields (base URL, reports)."""
    reports: queue.Queue[dict[str, Any]] = queue.Queue()
    app = create_app(Settings(db_path=db_path))
    add_test_routes(app, reports)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, name="slidefind-test-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("the test server did not start")
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}", reports
    finally:
        server.should_exit = True
        thread.join(15)


def _stop(process: "subprocess.Popen[bytes]") -> None:
    if process.poll() is not None:
        return
    if sys.platform == "win32":  # the browser starts child processes; end the whole tree
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        process.terminate()
    try:
        process.wait(15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(15)


def run_page(
    browser: str,
    url: str,
    reports: "queue.Queue[dict[str, Any]]",
    profile: Path,
    timeout: float = 180,
) -> dict[str, Any]:
    """Open ``url`` in a headless browser and return the report it posts."""
    command = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        f"--user-data-dir={profile}",
        "--window-size=1280,900",
        url,
    ]
    if sys.platform.startswith("linux"):
        command.insert(1, "--no-sandbox")  # CI runners and containers
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return reports.get(timeout=timeout)
    except queue.Empty:
        raise AssertionError(f"the browser did not report within {timeout}s: {url}") from None
    finally:
        _stop(process)


def failures(report: dict[str, Any]) -> list[str]:
    return [f"{r['name']}: {r.get('error')}" for r in report["results"] if not r["ok"]]


def declared_tests(path: Path) -> int:
    """How many ``test("...")`` blocks a test file declares."""
    return len(re.findall(r'^test\(\s*"', path.read_text(encoding="utf-8"), flags=re.MULTILINE))
