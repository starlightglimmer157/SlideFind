# SlideFind

SlideFind is a local-first search engine for PDF pages and PowerPoint slides. It runs offline and will use a positional SQLite index implemented by this project rather than SQLite FTS or an external search engine.

Implemented so far: parsing, analysis, the index, BM25F ranking, incremental indexing, search, the HTTP API, the web interface and the benchmark (batches B0–B9 in `docs/SPEC.md`).

## Quick start

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install ".[dev]"
.\.venv\Scripts\slidefind serve --db slidefind.db
```

Then open <http://127.0.0.1:8000/> in a browser. Under **Library**, paste the full path of a folder with PDF or PowerPoint files and choose **Add folder**; indexing starts on its own. When the indexing panel says *Completed*, go to **Search**. See "Using the web interface" below.

## Requirements

- Python 3.11 or newer
- Git

All runtime and development dependencies are pinned in `pyproject.toml`.

## Setup

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install ".[dev]"
```

Python 3.11 can be used in place of 3.12.

### macOS or Linux

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install ".[dev]"
```

## Checks

Run the checks through the virtual environment so they use the pinned tools:

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m mypy
```

On macOS or Linux, replace `.\.venv\Scripts\python` with `.venv/bin/python`.

Two tests in `tests/integration/test_web_ui.py` run the web UI's own test pages in headless Chrome or Edge. They find the browser on `PATH` or in the usual Windows install folders, or use the `SLIDEFIND_BROWSER` environment variable (the full path to the browser). Without a browser they are skipped locally. On CI (where `CI` is set) a missing browser fails them instead.

## Test fixtures

The repository includes generated fixtures in `tests/fixtures/`:

- `sample.pdf`: one text page and one empty page.
- `sample-duplicate.pdf`: a byte-identical copy of `sample.pdf`.
- `sample.pptx`: a titled slide with body text, a table, and speaker notes, followed by a slide without a title placeholder.
- `corrupt.pdf`: invalid PDF content for parser error tests.

Regenerate them after installing the `dev` extra:

```powershell
.\.venv\Scripts\python tests\fixtures\make_fixtures.py
```

ReportLab is a development-only dependency used solely to generate the PDF fixture.

## Searching

Query syntax:

| Query | Meaning |
|---|---|
| `graph search` | Bare terms, OR-combined and ranked. Words are matched by stem, so `graphs` finds `graph`. |
| `"shortest path"` | A quoted phrase: required, matched exactly, word for word, within one field (title, body, notes). |
| `"graph search" "priority queue"` | Several phrases: all are required. |
| `dijkstra "shortest path"` | Bare terms next to phrases rank the units that contain every phrase. |
| `C++`, `C#`, `A*`, `TCP/IP`, `O(n log n)`, `x_i`, `3.14` | Technical tokens are kept whole (see `docs/decisions/analysis.md`). |

- Stop words such as `the` and `of` are ignored as bare terms unless nothing else is left. Inside phrases they count.
- An unmatched `"` is treated as ordinary text.
- Queries are limited to 500 characters.
- A query with nothing searchable returns no results rather than an error.

Search an existing index from the command line:

```powershell
.\.venv\Scripts\python -m slidefind.search index.db 1 '"priority queue" heap' --type pptx --limit 5
```

Details are in `docs/decisions/search.md`.

## Package structure

```text
slidefind/
  models.py
  analysis/
  api/
    app.py          application factory
    routes.py       /api endpoints
    schemas.py      frozen API models
    responses.py    additional response models
    server.py       slidefind serve
  index/
    schema.sql
  indexing/
  parsing/
  ranking/
  search/
  web/            browser UI: index.html, style.css, app.js and modules
tests/
  fakes.py
  fixtures/
  benchmark/      benchmark tests
  integration/
  unit/
  web/            browser test pages
benchmarks/       python -m benchmarks (see benchmarks/README.md)
  corpus/         evaluation corpus and manifest
  queries.csv
  qrels.csv
docs/
  decisions/
  handoffs/
```

Each Python package has an `__init__.py`.

## Indexing

Index a folder from the command line (it is registered as a collection the first time):

```powershell
.\.venv\Scripts\python -m slidefind.indexing index.db C:\path\to\slides
.\.venv\Scripts\python -m slidefind.indexing index.db C:\path\to\slides --full
```

Indexing is incremental. Each run:

1. Scans the folder recursively for `.pdf` and `.pptx` files, in sorted order. Office lock files (`~$...`) and other types are counted as unsupported. Directory symlinks and junctions are not followed. A file symlink is used only if it points to a file inside the folder.
2. Skips a file whose size, modification time and parser and analyzer versions are unchanged, without reading it.
3. Otherwise hashes it (SHA-256). If identical content is already indexed with the same versions, the file is linked to it without parsing. This covers duplicates, renames and touched files.
4. Otherwise parses the file, analyzes every field and writes the document in one transaction.
5. Removes records of files that are gone, then any document no file links to.

A file that cannot be parsed or read is reported and unlinked at once, so its previous content stops being searchable immediately. Content still used by an identical file elsewhere in the folder is kept.

If the folder is missing or cannot be listed, the run stops before changing anything. A subfolder that cannot be read keeps its existing records.

`--full` re-parses every file, including unchanged and previously failed ones.

Details are in `docs/decisions/indexing.md`.

## Running the API

Installing the project (see Setup) also installs the `slidefind` command. Start the server:

```powershell
.\.venv\Scripts\slidefind serve --db index.db --port 8000
```

On macOS or Linux use `.venv/bin/slidefind`. `python -m slidefind.api serve` does the same.

- `--db`: the index database file, created if missing. Default: the `SLIDEFIND_DB` environment variable, or `slidefind.db` in the current folder.
- `--port`: default 8000.
- The server listens on `127.0.0.1` only and has no `--host` option. There is no authentication.
- Requests are accepted only with a `Host` header of `127.0.0.1` or `localhost` (with any port). No CORS headers are sent, so only pages served by this server can read its responses. The web UI is served from the same address at `/`.
- Requests that change something (POST) are refused with 403 when a browser marks them as coming from another web site. curl and scripts are not affected.
- Indexing jobs are kept in memory: job IDs restart at 1 and old jobs are gone after a restart. The index itself persists.

API documentation: `http://127.0.0.1:8000/api/docs` (Swagger UI) and `http://127.0.0.1:8000/api/openapi.json`. The Swagger page loads its scripts from cdn.jsdelivr.net, so it needs internet access; the OpenAPI JSON does not.

| Method and path | Purpose |
|---|---|
| `GET /api/health` | The server is running (does not check the database) |
| `GET /api/collections` | List registered folders |
| `POST /api/collections` `{"root": "<absolute folder>"}` | Register a folder: 201, 400 bad folder, 409 already registered |
| `GET /api/collections/{id}` | One collection |
| `POST /api/collections/{id}/index[?full=true]` | Start an indexing job: 202, 404, 409 if a job is running or the folder is gone |
| `GET /api/jobs/{id}` | `state`, `total`, `done`, `skipped`, `failed`, `errors` |
| `GET /api/jobs/{id}/report` | Every counter, the current file and every issue |
| `GET /api/search?collection_id&q&type&name&limit&offset` | Ranked pages and slides (`type` is `pdf` or `pptx`, `limit` 1–50, default 10) |
| `GET /api/documents/{id}` | Metadata, paths and unit count |
| `GET /api/documents/{id}/units/{n}` | Text of page or slide `n` |
| `GET /api/documents/{id}/file` | The source file (PDF inline, PPTX as a download) |

Errors always look like `{"error": {"code": "not_found", "message": "collection 9 does not exist"}}`. Invalid parameters give 422 with code `invalid_request`.

Example session (PowerShell; use `curl` with `'` quoting on macOS or Linux):

```powershell
curl.exe http://127.0.0.1:8000/api/health
curl.exe -X POST http://127.0.0.1:8000/api/collections -H "Content-Type: application/json" --data-binary "@body.json"
# body.json: {"root": "C:\\path\\to\\slides"}   (forward slashes also work: "C:/path/to/slides")
curl.exe -X POST http://127.0.0.1:8000/api/collections/1/index
curl.exe http://127.0.0.1:8000/api/jobs/1
curl.exe -G http://127.0.0.1:8000/api/search --data-urlencode "collection_id=1" --data-urlencode "q=dijkstra"
```

A phrase query is easiest from a file, because PowerShell strips the quotes: put `"priority queue"` in `q.txt` and pass `--data-urlencode "q@q.txt"`.

A search result is one page or slide:

```json
{"total": 1, "took_ms": 3.1, "results": [{
  "document_id": 2, "document_name": "sample.pptx", "document_title": "SlideFind PPTX Fixture",
  "paths": ["sample.pptx"], "file_type": "pptx", "unit_kind": "slide", "unit_number": 1,
  "section": "Graph Search", "score": 0.3664,
  "snippet": {"text": "Speaker note: compare the priority queue implementations.",
              "highlights": [[26, 40]], "field": "notes"},
  "explanation": [{"term": "prioriti", "idf": 1.204, "weighted_tf": 0.2154, "score": 0.1832},
                  {"term": "queue", "idf": 1.204, "weighted_tf": 0.2154, "score": 0.1832}]
}]}
```

This is the SPEC result shape plus `document_title` and `snippet.field`. Highlights are `[start, end)` offsets in Unicode code points into `snippet.text`.

Details are in `docs/decisions/api.md`.

## Using the web interface

Start the server (see "Running the API") and open `http://127.0.0.1:8000/`, or the port you chose. The page is served by the same server, so there is nothing else to install or configure, and it works offline. Use the address exactly as printed (`127.0.0.1` or `localhost`); other host names are refused.

**Add and index a folder (Library tab):**

1. Paste the folder's full path, for example `C:\Users\you\Documents\Lectures` or `/home/you/lectures`. Browsers can't give a local server a folder's location, so there is no folder picker.
2. Choose **Add folder**. With *Start indexing after adding* ticked, indexing starts at once.
3. The indexing panel shows progress (files done of files found), then the result. Files that could not be read are listed with the reason; the rest of the folder is still indexed.
4. **Index** later to pick up changed, new or deleted files; only changed files are read. **Full re-index** re-reads everything.

Only one indexing job runs at a time. You can search while a job runs; results update when it finishes.

**Search (Search tab):**

- Choose the folder in the **Folder** menu at the top. The choice is kept in the page address, so reloading or bookmarking keeps it.
- Type a query and press Enter. Use quotes for an exact phrase: `dijkstra "priority queue"`. **Query syntax** under the search box explains the rules.
- Each result is one PDF page or one slide, labelled *PDF · Page n* or *PPTX · Slide n*. The matching words are highlighted in the snippet, and *Matched in* names the field the snippet comes from (page text, slide title, slide text or speaker notes).
- **Why this result** shows the score of each matched term. **Show page text** or **Show slide text** shows the whole page or slide.
- **Open PDF at page n** opens the PDF at that page in browsers whose PDF viewer supports `#page=`. PowerPoint files can't be opened at a slide from a browser, so they are offered as a download.
- Filter by type or by text in the file name. Choose 10, 20 or 50 results per page.

**Troubleshooting:**

| Symptom | Cause and fix |
|---|---|
| "Can't reach the SlideFind server" banner | The server stopped. Run `slidefind serve` again with the same `--db`; the page reconnects by itself within a few seconds, or choose **Retry now**. |
| `{"error": {"code": "invalid_host", ...}}` instead of the page | Open `http://127.0.0.1:<port>/` or `http://localhost:<port>/`, not the machine's network name or IP address. |
| "That folder can't be used" | The path does not exist, is not a folder, or is relative. Paste the full path. |
| "Another indexing job is still running" | Wait for the current job to finish; the panel shows its progress. |
| A new or changed file is not found | Choose **Index** for its folder again. |
| "The server no longer knows this job" | The server was restarted during indexing. The index is consistent; choose **Index** again to finish. |
| A PDF opens at page 1 | That browser's PDF viewer ignores `#page=`; use the page number on the result. |
| Port already in use | Start with another port: `slidefind serve --port 8001`. |

## Benchmark

The benchmark indexes an authored 36-unit PDF and PPTX corpus with SlideFind itself, runs 49 judged queries through the real search, and reports Precision@5, Recall@10, MRR and nDCG@10 for BM25F and three baseline rankers. It also measures indexing and query performance, including scaling. It runs offline:

```powershell
.\.venv\Scripts\python -m benchmarks run --out benchmarks\results\latest
.\.venv\Scripts\python -m benchmarks run --quick --out benchmarks\results\quick    # a few seconds
.\.venv\Scripts\python -m benchmarks compare benchmarks\results\quick benchmarks\results\latest
```

Reports are written as `report.json`, CSV files and `report.md` in the output folder (default `benchmarks/results/<UTC time>/`, ignored by Git). Method, metric definitions, the dataset and its judgments, and limitations are in `benchmarks/README.md`.

## Contracts

Shared dataclasses and protocols are in `slidefind/models.py`. The in-memory `IndexReader` test implementation is `tests.fakes.FakeIndexReader`.

The SQLite DDL is in `slidefind/index/schema.sql`. The schema enables WAL mode and foreign-key enforcement when loaded. Every future SQLite connection must also execute `PRAGMA foreign_keys=ON`, because SQLite stores that setting per connection.

API request and response models are in `slidefind/api/schemas.py`. Error payloads use this form:

```json
{"error": {"code": "not_found", "message": "Document not found"}}
```

The authoritative architecture and contracts remain in `docs/SPEC.md`.
