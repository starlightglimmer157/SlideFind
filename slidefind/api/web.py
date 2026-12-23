"""Static files for the web UI (B8), served from the same origin as the API.

Only single-segment names with a known extension are served from the web
folder, so requests cannot reach subfolders, Python modules or anything
outside it. Until B8 adds ``index.html``, ``GET /`` answers 404.
"""

import re
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from .dependencies import get_services
from .errors import ApiError

MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
_ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")

router = APIRouter(include_in_schema=False)


def web_file(web_dir: Path, name: str) -> Path | None:
    """The file ``name`` directly inside ``web_dir``, if it may be served."""
    if not _ASSET_NAME.fullmatch(name) or Path(name).suffix.lower() not in MEDIA_TYPES:
        return None
    root = web_dir.resolve()
    candidate = (root / name).resolve()
    if candidate.parent != root or not candidate.is_file():
        return None
    return candidate


def _serve(request: Request, name: str) -> FileResponse:
    path = web_file(get_services(request).settings.web_dir, name)
    if path is None:
        raise ApiError(404, "not_found", "no such page")
    return FileResponse(
        path,
        media_type=MEDIA_TYPES[path.suffix.lower()],
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"},
    )


@router.get("/")
def index(request: Request) -> FileResponse:
    return _serve(request, "index.html")


@router.get("/{name}")
def asset(request: Request, name: str) -> FileResponse:
    return _serve(request, name)
