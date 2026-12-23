"""HTTP API: a thin FastAPI layer over indexing (B5) and search (B6).

Importing this package creates no database and starts no job. Build an app
with ``create_app(Settings(db_path=...))``; it opens the database when it
starts.
"""

from .app import create_app
from .config import Settings

__all__ = ["Settings", "create_app"]
