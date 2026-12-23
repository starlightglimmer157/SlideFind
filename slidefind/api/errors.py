"""Error responses: every error is ``{"error": {"code": ..., "message": ...}}``.

Routes raise ApiError for expected failures. Exceptions from lower layers
that reach this module are mapped here, and anything unexpected becomes a
generic 500. Messages never contain stack traces, database paths or other
server internals; the details go to the ``slidefind.api`` log instead.
"""

import logging
from collections.abc import Iterable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from slidefind.index import NotFoundError, StorageError

from .schemas import ErrorResponse

logger = logging.getLogger("slidefind.api")

MAX_VALIDATION_ERRORS = 5
STORAGE_MESSAGE = "The index database could not be read or written."
INTERNAL_MESSAGE = "An unexpected error occurred."

# OpenAPI descriptions of the error responses, by status code.
ERROR_DESCRIPTIONS: dict[int, str] = {
    400: "Bad request (`invalid_root`, `query_too_long`, `invalid_range`, `invalid_host`)",
    403: "Sent by a page of another web site (`cross_origin`)",
    404: "Not found (`not_found`, `file_unavailable`)",
    409: "Conflict (`already_registered`, `job_conflict`, `root_unavailable`)",
    416: "Range outside the file (`range_not_satisfiable`)",
    422: "Invalid parameters or body (`invalid_request`)",
    500: "Server error (`storage_error`, `internal_error`)",
}


class ApiError(Exception):
    """An expected failure with its HTTP status and stable error code."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_body(code: str, message: str) -> dict[str, Any]:
    return ErrorResponse.model_validate(
        {"error": {"code": code, "message": message}}
    ).model_dump()


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(error_body(code, message), status_code=status_code)


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """The ``responses=`` argument documenting these error statuses in OpenAPI."""
    return {
        code: {"model": ErrorResponse, "description": ERROR_DESCRIPTIONS[code]}
        for code in status_codes
    }


def describe_validation_errors(errors: Iterable[Any]) -> str:
    """"query.limit: Input should be ..." for the first few errors. Input
    values are not echoed back."""
    parts = []
    for error in list(errors)[:MAX_VALIDATION_ERRORS]:
        location = ".".join(str(part) for part in error.get("loc", ()))
        message = str(error.get("msg", "invalid value"))
        parts.append(f"{location}: {message}" if location else message)
    return "; ".join(parts) or "invalid request"


_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


async def _api_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return error_response(exc.status_code, exc.code, exc.message)


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return error_response(422, "invalid_request", describe_validation_errors(exc.errors()))


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) else "request failed"
    response = error_response(exc.status_code, code, message)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _not_found(request: Request, exc: Exception) -> JSONResponse:
    # Messages from the index name the missing id ("collection 7 does not exist").
    return error_response(404, "not_found", str(exc))


async def _storage_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error("storage error on %s %s", request.method, request.url.path, exc_info=exc)
    return error_response(500, "storage_error", STORAGE_MESSAGE)


def _is_sqlite_error(exc: Exception) -> bool:
    """A raw sqlite3 error that the index layer did not wrap in StorageError.
    Checked by module name: only ``slidefind.index`` may import sqlite3."""
    return any(cls.__module__ in ("sqlite3", "_sqlite3") for cls in type(exc).__mro__)


async def _internal_error(request: Request, exc: Exception) -> JSONResponse:
    if _is_sqlite_error(exc):
        return await _storage_error(request, exc)
    logger.error("unexpected error on %s %s", request.method, request.url.path, exc_info=exc)
    return error_response(500, "internal_error", INTERNAL_MESSAGE)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(NotFoundError, _not_found)
    app.add_exception_handler(StorageError, _storage_error)
    app.add_exception_handler(Exception, _internal_error)
