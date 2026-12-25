"""API construction, lifecycle, configuration and the ``slidefind serve`` command."""

import os
import sqlite3
import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from slidefind.api import Settings, create_app
from slidefind.api import server as server_module
from slidefind.api.config import DB_ENV_VAR, default_web_dir
from slidefind.api.dependencies import Services
from slidefind.api.errors import describe_validation_errors
from slidefind.api.responses import unit_text
from slidefind.api.security import host_name, is_cross_site
from slidefind.api.sources import contained_file, find_source
from slidefind.index import StorageError


def test_importing_the_api_creates_no_database_and_starts_nothing(tmp_path: Path) -> None:
    code = (
        "import threading\n"
        "import slidefind.api, slidefind.api.app, slidefind.api.routes, slidefind.api.web\n"
        "import slidefind.api.server, slidefind.api.dependencies, slidefind.api.sources\n"
        "print(threading.active_count())\n"
    )
    env = os.environ | {DB_ENV_VAR: str(tmp_path / "from-env.db"), "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert result.stdout.strip() == "1"  # only the main thread
    assert list(tmp_path.iterdir()) == []  # neither slidefind.db nor from-env.db


def test_create_app_opens_nothing_until_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "index.db"
    app = create_app(Settings(db_path=db))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(DB_ENV_VAR, str(tmp_path / "env.db"))
    from_env = create_app()
    assert isinstance(app, FastAPI) and isinstance(from_env, FastAPI)
    assert list(tmp_path.iterdir()) == []

    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert db.is_file()  # the schema is created at startup
        assert isinstance(app.state.services, Services)
        assert client.get("/api/health").status_code == 200
    assert not hasattr(app.state, "services")  # released on shutdown

    with TestClient(from_env, base_url="http://127.0.0.1"):
        assert (tmp_path / "env.db").is_file()


def test_startup_fails_on_a_database_of_another_application(tmp_path: Path) -> None:
    foreign = tmp_path / "other.db"
    with sqlite3.connect(foreign) as connection:
        connection.execute("CREATE TABLE unrelated (x INTEGER)")
    connection.close()
    app = create_app(Settings(db_path=foreign))
    with pytest.raises(StorageError), TestClient(app, base_url="http://127.0.0.1"):
        pass


def test_settings_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="memory"):
        Settings(db_path=Path(":memory:"))
    with pytest.raises(ValueError, match="allowed_hosts"):
        Settings(db_path=tmp_path / "x.db", allowed_hosts=())
    monkeypatch.delenv(DB_ENV_VAR, raising=False)
    assert Settings.from_env().db_path == Path("slidefind.db")
    monkeypatch.setenv(DB_ENV_VAR, str(tmp_path / "chosen.db"))
    defaults = Settings.from_env()
    assert defaults.db_path == tmp_path / "chosen.db"
    assert defaults.allowed_hosts == ("127.0.0.1", "localhost")
    assert defaults.web_dir == default_web_dir()
    assert defaults.web_dir.name == "web"
    assert (defaults.web_dir / "__init__.py").is_file()


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("127.0.0.1:8000", "127.0.0.1"),
        ("LocalHost:80", "localhost"),
        ("  localhost  ", "localhost"),
        ("[::1]:8000", "::1"),
        ("[::1]", "::1"),
        ("[broken", ""),
        ("", ""),
    ],
)
def test_host_name(header: str, expected: str) -> None:
    assert host_name(header) == expected


@pytest.mark.parametrize(
    ("method", "host", "origin", "fetch_site", "expected"),
    [
        ("POST", "127.0.0.1:8000", "http://127.0.0.1:8000", None, False),
        ("POST", "localhost:8000", "HTTP://LOCALHOST:8000", "same-origin", False),
        ("POST", "127.0.0.1:8000", None, "same-origin", False),
        ("POST", "127.0.0.1:8000", None, "none", False),
        ("POST", "127.0.0.1:8000", None, None, False),  # curl, scripts
        ("POST", "127.0.0.1:8000", "https://evil.example", None, True),
        ("POST", "127.0.0.1:8000", "http://127.0.0.1:9000", None, True),
        ("POST", "127.0.0.1:8000", "http://localhost:8000", None, True),  # other host name
        ("POST", "127.0.0.1:8000", "null", None, True),
        ("POST", "127.0.0.1:8000", None, "cross-site", True),
        ("POST", "127.0.0.1:8000", None, "same-site", True),
        ("DELETE", "127.0.0.1:8000", "https://evil.example", None, True),
        ("GET", "127.0.0.1:8000", "https://evil.example", "cross-site", False),
        ("HEAD", "127.0.0.1:8000", "https://evil.example", None, False),
    ],
)
def test_is_cross_site(
    method: str, host: str, origin: str | None, fetch_site: str | None, expected: bool
) -> None:
    assert is_cross_site(method, host, origin, fetch_site) is expected


def test_contained_file(tmp_path: Path) -> None:
    root = (tmp_path / "root").resolve()
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.pdf").write_bytes(b"a")
    (tmp_path / "outside.pdf").write_bytes(b"o")
    assert contained_file(root, "sub/a.pdf") == root / "sub" / "a.pdf"
    for hostile in (
        "../outside.pdf",
        "sub/../../outside.pdf",
        str(tmp_path / "outside.pdf"),
        "/outside.pdf",
        "C:/outside.pdf",
        "sub\\..\\..\\outside.pdf",
        "",
        "sub",  # a folder, not a file
        "sub/missing.pdf",
    ):
        assert contained_file(root, hostile) is None, hostile
    assert find_source(str(root), ["sub/missing.pdf", "sub/a.pdf"]) == root / "sub" / "a.pdf"
    # Roots are stored resolved; one that no longer resolves to itself is refused.
    assert find_source(str(root / "sub" / ".."), ["sub/a.pdf"]) is None
    assert find_source(str(tmp_path / "gone"), ["sub/a.pdf"]) is None
    assert find_source("bad\x00root", ["sub/a.pdf"]) is None


def test_unit_text_joins_title_body_and_notes() -> None:
    assert unit_text({"title": "T", "body": "B", "notes": "N", "doc_title": "D"}) == "T\n\nB\n\nN"
    assert unit_text({"body": "only body", "title": ""}) == "only body"
    assert unit_text({}) == ""


def test_validation_messages_name_the_field_and_not_the_value() -> None:
    errors = [
        {"loc": ("query", "limit"), "msg": "Input should be less than or equal to 50", "input": 99}
    ] * 7
    message = describe_validation_errors(errors)
    assert message.count("query.limit: Input should be less than or equal to 50") == 5
    assert "99" not in message
    assert describe_validation_errors([]) == "invalid request"


def test_serve_binds_to_loopback_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: calls.append((app, kw)))
    db = tmp_path / "served.db"
    assert server_module.main(["serve", "--db", str(db), "--port", "8123"]) == 0
    (app, options), = calls
    assert isinstance(app, FastAPI)
    assert options == {"host": "127.0.0.1", "port": 8123}
    # The command checks the database before starting Uvicorn, creating it if missing.
    with sqlite3.connect(db) as check:
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master")}
    assert {"collections", "files", "documents", "units"} <= tables


@pytest.mark.parametrize("kind", ["not-sqlite", "folder", "missing-parent"])
def test_serve_reports_an_unusable_database_without_starting(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: calls.append(app))
    if kind == "not-sqlite":
        db = tmp_path / "notes.db"
        db.write_text("plain text\n" * 100, encoding="utf-8")
    elif kind == "folder":
        db = tmp_path
    else:
        db = tmp_path / "missing" / "index.db"
    assert server_module.main(["serve", "--db", str(db)]) == 2
    assert calls == []
    err = capsys.readouterr().err
    assert err.startswith("slidefind serve: cannot open index database")
    assert "Traceback" not in err and len(err.strip().splitlines()) == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["serve", "--host", "0.0.0.0"],
        ["serve", "--port", "0"],
        ["serve", "--port", "70000"],
        ["serve", "--port", "http"],
        [],
        ["index"],
    ],
)
def test_serve_rejects_bad_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        server_module.build_parser().parse_args(argv)
    assert raised.value.code == 2


def test_serve_database_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(DB_ENV_VAR, raising=False)
    assert server_module.build_parser().parse_args(["serve"]).db == "slidefind.db"
    monkeypatch.setenv(DB_ENV_VAR, str(tmp_path / "env.db"))
    args = server_module.build_parser().parse_args(["serve"])
    assert (args.db, args.port) == (str(tmp_path / "env.db"), 8000)


def test_console_script_is_registered() -> None:
    scripts = {ep.name: ep.value for ep in entry_points(group="console_scripts")}
    assert scripts["slidefind"] == "slidefind.api.server:main"
