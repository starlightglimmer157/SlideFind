"""Locating a document's source file on disk, inside its collection root only.

Files are served by document ID, never by a path from the request. The
candidate paths are the document's linked ``files.path`` values (relative,
"/" separated, written by B5). Each is joined to the resolved root, resolved
again (following symlinks and junctions) and used only if it is still a
regular file inside the root.
"""

import logging
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from fastapi.responses import FileResponse
from starlette.types import Message, Receive, Scope, Send

from slidefind.indexing import RootUnavailableError, resolve_root
from slidefind.indexing.scanner import is_within

from .errors import error_response

logger = logging.getLogger("slidefind.api")

MEDIA_TYPES = {
    "pdf": "application/pdf",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def contained_file(root: Path, relative: str) -> Path | None:
    """``root / relative`` resolved, if it is a regular file inside ``root``.

    ``root`` must already be resolved. Absolute paths, drive letters and
    ``..`` parts are refused before touching the filesystem.
    """
    parts = PurePosixPath(relative).parts
    if (
        not parts
        or PurePosixPath(relative).is_absolute()
        or any(part in ("", ".", "..") or ":" in part or "\\" in part for part in parts)
    ):
        logger.warning("refusing indexed path that is not a plain relative path: %r", relative)
        return None
    try:
        resolved = root.joinpath(*parts).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not is_within(resolved, root):
        logger.warning("refusing %r: it resolves outside the collection root", relative)
        return None
    if not resolved.is_file():
        return None
    return resolved


def find_source(root: str, paths: Sequence[str]) -> Path | None:
    """The first linked path that is still an existing file inside ``root``.

    ``root`` is the stored collection root, which is stored resolved. If it
    no longer resolves to itself (the folder was replaced by a symlink or
    junction), nothing is served. Returns None in that case, when the root is
    unavailable, or when no linked file is left (moved or deleted and not
    reindexed yet).
    """
    try:
        resolved_root = resolve_root(root)
    except (RootUnavailableError, ValueError):
        return None
    if resolved_root != Path(root):
        logger.warning("refusing to serve from %r: the folder now resolves elsewhere", root)
        return None
    for relative in paths:
        found = contained_file(resolved_root, relative)
        if found is not None:
            return found
    return None


class SourceFileResponse(FileResponse):
    """FileResponse whose Range errors use the API error shape.

    Starlette answers a malformed Range header with a plain-text 400 and an
    unsatisfiable one with an empty 416, from inside the response. Those are
    the only non-2xx statuses a FileResponse sends, so they are replaced
    here; valid ranges (206) pass through unchanged.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        replaced = False

        async def guarded_send(message: Message) -> None:
            nonlocal replaced
            if replaced:
                return  # drop the original error body
            if message["type"] == "http.response.start" and message["status"] in (400, 416):
                replaced = True
                if message["status"] == 400:
                    response = error_response(400, "invalid_range", "The Range header is invalid.")
                else:
                    response = error_response(
                        416, "range_not_satisfiable", "The requested range is outside the file."
                    )
                    for name, value in message.get("headers", []):
                        if name.lower() == b"content-range":
                            response.headers["content-range"] = value.decode("latin-1")
                await response(scope, receive, send)
                return
            await send(message)

        await super().__call__(scope, receive, guarded_send)
