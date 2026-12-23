# SlideFind

SlideFind is a local-first search engine for PDF pages and PowerPoint slides. It runs offline and will use a positional SQLite index implemented by this project rather than SQLite FTS or an external search engine.

This branch contains batch B0 only: package structure, frozen contracts, database schema, API schemas, generated fixtures, and test support. Parsing, analysis, indexing, ranking, search, API routes, and the web interface are intentionally not implemented yet.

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
    schemas.py
  index/
    schema.sql
  indexing/
  parsing/
  ranking/
  search/
  web/
tests/
  fakes.py
  fixtures/
  integration/
  unit/
benchmarks/
  corpus/
docs/
  decisions/
  handoffs/
```

Each Python package has an `__init__.py`. Empty module directories are reserved for the later batches defined in `docs/SPEC.md`.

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

## Contracts

Shared dataclasses and protocols are in `slidefind/models.py`. The in-memory `IndexReader` test implementation is `tests.fakes.FakeIndexReader`.

The SQLite DDL is in `slidefind/index/schema.sql`. The schema enables WAL mode and foreign-key enforcement when loaded. Every future SQLite connection must also execute `PRAGMA foreign_keys=ON`, because SQLite stores that setting per connection.

API request and response models are in `slidefind/api/schemas.py`. Error payloads use this form:

```json
{"error": {"code": "not_found", "message": "Document not found"}}
```

The authoritative architecture and contracts remain in `docs/SPEC.md`.
