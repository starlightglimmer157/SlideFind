"""API configuration. Nothing here touches the filesystem or the database."""

import os
from dataclasses import dataclass, field
from pathlib import Path

import slidefind.web

DEFAULT_DB_PATH = "slidefind.db"
DB_ENV_VAR = "SLIDEFIND_DB"
# The server binds to this address only (SPEC, "Security").
BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
# Host header values accepted, without the port. Anything else is rejected,
# which also blocks DNS-rebinding pages from reaching the API.
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost")


def default_web_dir() -> Path:
    """The packaged static UI folder (``slidefind/web/``)."""
    return Path(slidefind.web.__file__).resolve().parent


@dataclass(frozen=True)
class Settings:
    """Everything the application needs to start.

    ``db_path`` is opened (and created if new) when the application starts,
    not when Settings or the app object are created. It must be a file:
    background indexing jobs open their own connection to it.
    """

    db_path: Path
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
    web_dir: Path = field(default_factory=default_web_dir)

    def __post_init__(self) -> None:
        if str(self.db_path) == ":memory:":
            raise ValueError("db_path must be a file; ':memory:' is private to one connection")
        if not self.allowed_hosts:
            raise ValueError("allowed_hosts must not be empty")

    @classmethod
    def from_env(cls) -> "Settings":
        """Settings from ``SLIDEFIND_DB`` (default ``slidefind.db`` in the
        working directory)."""
        return cls(db_path=Path(os.environ.get(DB_ENV_VAR) or DEFAULT_DB_PATH))
