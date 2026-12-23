# HTTP API (B7)

Status: implemented in `slidefind/api/`. B0 contracts (`models.py`, `schema.sql`, `api/schemas.py`) and B1–B6 are unchanged.

## Shape

The API is a thin layer. Every route validates input, calls one existing component and maps its errors:

| Need | Component |
|---|---|
| collections, documents, units, linked paths | B3 `Repository` |
| starting and following indexing | B5 `JobManager` (and `resolve_root`) |
| search | B6 `SearchService.from_store` (BM25F) |

The `api` package runs no SQL, does not import `sqlite3`, and holds no parsing, ranking or query logic.

Modules:

| Module | Contents |
|---|---|
| `app.py` | `create_app(settings, registry_factory, analyzer_factory)` and the lifespan |
| `config.py` | `Settings` (database path, allowed hosts, web folder) |
| `dependencies.py` | `Services` and the `ServicesDep` dependency |
| `routes.py` | every `/api` route |
| `schemas.py` | frozen B0 request and response models |
| `responses.py` | additional response models and the conversions from internal objects |
| `errors.py` | `ApiError` and the exception handlers |
| `security.py` | Host header middleware |
| `sources.py` | finding a document's file inside its root |
| `web.py` | static UI files |
| `server.py` | `slidefind serve` |

## Lifecycle and dependency injection

- **Import and `create_app`** touch no files and start no threads (tested in a fresh interpreter).
- **Startup (lifespan):** opens the database once, so the schema is created and a foreign database fails at startup with `StorageError`. It then creates one `JobManager` and one analyzer and stores them as `app.state.services`.
- **Requests:** routes take `Services` through `Depends(get_services)` and open a short-lived `IndexStore` inside the route body. Opening it in a `yield` dependency would not work. FastAPI may run a dependency's setup, the route and the teardown on different worker threads, and a SQLite connection refuses use from another thread. Opening a connection costs a few PRAGMAs and a schema check.
- **Search consistency:** `SearchService.from_store` reads inside `IndexStore.snapshot()`, so a concurrent indexing job cannot mix two index versions in one answer.
- **Shutdown:** jobs cannot be cancelled (B5). The worker is a daemon thread, and B5 writes each file in its own transaction, so stopping mid-job leaves the index consistent and the next run finishes it. A warning is logged.
- **Tests** build apps with temporary databases and pass their own `registry_factory` to hold a job in `running` or make it fail. This is the same hook B5's `JobManager` already has.

## Endpoints and models

- The SPEC table is implemented under `/api`, including `/api/health`.
- `GET /api/collections/{id}` and `GET /api/jobs/{id}/report` are added.
- Request and response bodies use the B0 models in `schemas.py` where they exist: `CollectionCreate`, `CollectionResponse`, `JobResponse`, `ErrorResponse`, `DocumentResponse` and `UnitResponse`.
- **Additions, in `responses.py`:**
  - `HealthResponse`.
  - `JobReportResponse`: every `JobStatus` counter, `current`, `issues`, the timestamps and `finished`.
  - `SearchHitsResponse`: the SPEC `SearchResponse` plus `document_title` per result and `snippet.field`, the field the snippet came from. Both are values B6 already computes. Dropping them gives exactly the SPEC shape. A test compares that with B6's own `to_api_dict` for several queries, including scores.
  - The frozen `schemas.SearchResponse` forbids extra keys, so it rejects these responses as they are. A Python client that validates with it must drop the two keys first, or validate with `SearchHitsResponse`. JavaScript clients can ignore them.
- Every response is built field by field, so no internal dataclass is serialized.
- `UnitResponse.text` is title, body and notes, non-empty ones only, joined by a blank line. `doc_title` is left out because it is the same on every unit.

## Validation and errors

Every error is `{"error": {"code", "message"}}`.

| Status | Codes | When |
|---|---|---|
| 400 | `invalid_root` | relative, missing, not a folder, NUL character |
| 400 | `query_too_long` | over 500 characters (B6's own check) |
| 400 | `invalid_host` | Host header not allowed |
| 400 | `invalid_range` | malformed `Range` header on a file |
| 403 | `cross_origin` | a POST, PUT, PATCH or DELETE sent by a page of another origin |
| 404 | `not_found` | unknown collection, job, document, unit or route |
| 404 | `file_unavailable` | no linked file is left inside the root |
| 405 | `method_not_allowed` | wrong method on a known path |
| 409 | `already_registered` | the resolved folder is already a collection |
| 409 | `job_conflict` | a job is pending or running (one at a time, as in B5) |
| 409 | `root_unavailable` | the collection folder is gone when indexing starts |
| 416 | `range_not_satisfiable` | `Range` starts past the end of the file (`Content-Range` is kept) |
| 422 | `invalid_request` | wrong types, missing fields, out-of-range `limit`/`offset`, unknown fields, malformed JSON, empty root |
| 500 | `storage_error` | `StorageError` or a raw `sqlite3` error |
| 500 | `internal_error` | anything else, including unexpected `ValueError`s from lower layers |

Starlette answers bad `Range` headers from inside `FileResponse` with plain text. `SourceFileResponse` replaces those two statuses (400, 416) with the error shape and passes valid ranges (206) through.

- 422 messages name the field and the rule ("query.limit: Input should be less than or equal to 50") and never echo the value.
- 500 responses carry a fixed message. The exception and traceback go to the `slidefind.api` logger.
- Raw `sqlite3` errors are recognized by their class's module, because only `slidefind.index` may import `sqlite3` (an existing test enforces this).
- `root_unavailable` does not repeat the folder path. Messages for a root the user just submitted do include it, because it is their own input.

## Security (SPEC rules, each tested)

- **Bind to 127.0.0.1:** `slidefind serve` always passes `host="127.0.0.1"` and offers no `--host` option.
- **Host header:**
  - `HostCheckMiddleware` rejects anything whose host part is not `127.0.0.1` or `localhost`, before routing. This includes an empty Host header, `[::1]` and look-alikes such as `127.0.0.1.evil.example`.
  - This blocks DNS-rebinding pages.
- **No permissive CORS:** no CORS middleware is installed, so no `Access-Control-*` header is ever sent, and a preflight gets 405. The UI must be served by this server (same origin).
- **Cross-site writes:**
  - A page on another site can still send a request straight to `http://127.0.0.1:<port>`. The browser then sends a valid Host header, and a body-less `POST /api/collections/{id}/index` needs no preflight. The page cannot read the answer, but the job would start.
  - So the same middleware refuses POST, PUT, PATCH and DELETE with 403 `cross_origin` in two cases: when `Origin` is anything but `http://` plus the request's own Host, and, without `Origin`, when `Sec-Fetch-Site` is anything but `same-origin` or `none`.
  - Requests with neither header come from local programs such as curl and are allowed.
  - GET requests are not blocked: they change nothing, and their responses cannot be read cross-origin.
  - This goes beyond the SPEC's security list, which does not mention cross-site requests.
- **Files only by document ID:** no route takes a path.
  - `GET /api/documents/{id}/file` tries the document's linked `files.path` values in sorted order.
  - Each must be a plain relative path, with no `..`, drive letter, backslash or absolute form.
  - Each is joined to the resolved root, resolved again (following symlinks and junctions) and used only if it is a regular file inside the root.
  - A row pointing outside the root is skipped and logged, and is never served.
  - Roots are stored resolved. If the registered folder no longer resolves to itself, for example because it was replaced by a symlink or junction, nothing is served from it.
- **Static UI:** only single-segment names with an `.html`, `.js`, `.css`, `.svg`, `.png` or `.ico` extension are served, directly from the web folder. This keeps `__init__.py` and anything outside the folder private.

## Limitations

- No authentication. Any local process can call the API, which is acceptable for a loopback-only MVP.
- Jobs are in memory: IDs restart at 1 after a restart, and only one job runs at a time across all collections (B5).
- A served file is the file now at a linked path. It is not re-hashed, so an edit made since the last index run is served as is.
- `/api/docs` loads Swagger UI from cdn.jsdelivr.net. Offline, use `/api/openapi.json`.
- Collections cannot be renamed or deleted. The schema has a root only, and there is no delete in the SPEC table.
- Registering a folder does not start indexing; the client calls `POST /api/collections/{id}/index`.
