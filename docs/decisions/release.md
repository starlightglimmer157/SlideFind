# Release and integration decisions (B10)

B10 checked the whole system against the MVP acceptance criteria in `docs/SPEC.md`, fixed the integration defects it found and prepared the repository for a 0.1.0 release. It added no features and changed no contract (`models.py`, `schema.sql`, `api/schemas.py`), ranking parameter or relevance judgment. The criterion-by-criterion evidence is in `docs/RELEASE_CHECKLIST.md`.

## Defects fixed

| Defect | Fix | Regression tests |
|---|---|---|
| `python -m slidefind.search missing.db 1 x` created an empty `missing.db`, then reported that collection 1 does not exist. | The search CLI checks that the database file exists before opening it and exits 2 with `index database not found: <path>`. | `tests/integration/test_cli.py::test_search_does_not_create_a_missing_database` |
| `slidefind serve --db <path>` printed a 45-line startup traceback (exit 3) when the path was a folder, was in a missing folder, or was a file that is not SQLite. | `serve` opens and closes the index once before starting Uvicorn. On `StorageError` it prints one line, `slidefind serve: cannot open index database <path>: <reason>`, and exits 2 without starting the server. | `tests/unit/test_api_app.py::test_serve_reports_an_unusable_database_without_starting` |
| Opening a file that is not an SQLite database raised a raw `sqlite3.DatabaseError` instead of the documented `StorageError`. The indexing and search CLIs showed a traceback. | `index.connection.connect` wraps SQLite errors raised while configuring or checking the database in `StorageError` (the contract already said "Raises StorageError if the file cannot be opened"). Both CLIs print the message and exit 2. | `tests/unit/test_index_store.py::test_file_that_is_not_sqlite_raises_storage_error`, `::test_folder_path_raises_storage_error`, `tests/integration/test_cli.py::test_unusable_database_gives_one_line_error` |

`slidefind serve` now creates a missing database file before Uvicorn starts, instead of in the application's startup. The behaviour seen by users is unchanged: the file is created either way. `create_app` itself still touches no files, so importing the API or building the app in tests has no side effects.

## Security model

SlideFind is a single-user tool for the local machine and has no authentication. The design, implemented in B7, depends on the server being reachable only from the same computer:

| Rule | Where | Tests |
|---|---|---|
| Bind to `127.0.0.1` only; no `--host` option | `api/server.py`, `api/config.py` | `test_api_app.py::test_serve_binds_to_loopback_only`, `::test_serve_rejects_bad_arguments` |
| `Host` must be `127.0.0.1` or `localhost` (any port), blocking DNS rebinding | `api/security.py` | `test_api_security.py::test_local_host_headers_are_accepted`, `::test_other_host_headers_are_rejected` |
| No CORS headers | no CORS middleware | `::test_no_cors_headers_are_sent` |
| Cross-site POST, PUT, PATCH and DELETE refused with 403 `cross_origin` | `api/security.py` | `::test_cross_site_writes_are_refused`, `::test_same_origin_and_non_browser_writes_are_allowed` |
| Files served only by document ID, after resolving the path (symlinks, junctions, a replaced root) and checking it is inside the registered root | `api/sources.py` | `::test_files_are_only_reachable_by_document_id`, `::test_file_rows_pointing_outside_the_root_are_never_served`, `::test_symlinks_out_of_the_root_are_never_served`, `::test_directory_links_out_of_the_root_are_never_served`, `::test_a_root_replaced_by_a_link_is_not_followed` |
| Errors never reveal the database path or internal details | `api/errors.py` | `::test_storage_errors_are_generic_and_logged`, `::test_responses_do_not_reveal_the_database_path` |
| Only the web folder's own files are served as static assets | `api/web.py` | `::test_web_files_are_served_from_the_web_folder_only`, `::test_packaged_web_folder_does_not_expose_python_files` |
| The UI renders document text with `textContent`, never `innerHTML`, and stores nothing in the browser | `slidefind/web/` | `tests/integration/test_web_ui.py` |

B10 review findings:

- The package makes no outbound network connections: no HTTP client or socket code in `slidefind/` or `benchmarks/`, and the web files load nothing from other hosts. The only external resource is the Swagger UI page at `/api/docs`, which loads scripts from cdn.jsdelivr.net when opened.
- SQL runs only inside `slidefind/index`. Every value is passed as a `?` parameter; f-strings only insert constant column lists and runs of `?` placeholders.
- Residual risk, accepted for a local tool: any program running as the same user can call the API, as with any local server. Exposing the port through a proxy or port forwarding would remove the protection; the README says not to.

## Packaging

- Version `0.1.0` (semantic versioning; the first release of the MVP). `slidefind.__version__`, the package metadata and `/api/health` report it.
- Build with the existing setuptools backend and no extra tools: `python -m pip wheel . --no-deps -w dist`. The wheel `slidefind-0.1.0-py3-none-any.whl` contains every module, `slidefind/index/schema.sql` and the web files (`*.html`, `*.js`, `*.css`), as declared in `[tool.setuptools.package-data]`. It does not contain the tests or the benchmark.
- The benchmark is a development tool that runs from the repository root (`python -m benchmarks`); it is not installed. Its corpus is 12 files, and its reports go to the ignored `benchmarks/results/`.
- Not published: no PyPI upload and no public GitHub release without the owner's approval.
- Python 3.11 and newer (`requires-python = ">=3.11"`). CI tests 3.11 and 3.12 on Ubuntu.

## Licence

Not chosen. The SPEC says to choose the licence with the owner, so B10 did not add one, and `pyproject.toml` has no licence field. The benchmark corpus is CC0-1.0. Runtime dependencies are permissively licensed (from installed package metadata): FastAPI, Pydantic and python-pptx are MIT; Uvicorn, Starlette and snowballstemmer are BSD-3-Clause; pypdfium2 is BSD-3-Clause and Apache-2.0. PyMuPDF (AGPL) was avoided on purpose (`docs/decisions/parsing.md`).

## Forbidden libraries

The SPEC forbids Whoosh, Lucene, Elasticsearch, rank-bm25, SQLite FTS and any library that indexes or ranks. A search of the repository finds none of them in code or dependencies. The only mentions are documentation: the stop-word list is described as Lucene's 33-word English set (copied as data, `docs/decisions/analysis.md`), and the benchmark README says it makes no claim about FTS5. The installed dependency set is FastAPI, Pydantic, Uvicorn, pypdfium2, python-pptx and snowballstemmer and their own dependencies.
