# SlideFind

SlideFind searches a folder of PDF and PowerPoint files and returns ranked **pages and slides**, not just file names. It runs on your own computer, works offline and needs no API key or account.

It exists for people with large folders of lecture slides and course PDFs who remember *what* a slide said but not *which file* or *which slide* it was on. A result names the page or slide, shows a highlighted snippet and explains its score.

The index and the ranking are written in this project: a positional inverted index stored in SQLite tables (no SQLite FTS), BM25F scoring and exact phrase matching. No search library such as Lucene, Whoosh, Elasticsearch or rank-bm25 is used.

Status: version 0.1.0, the MVP described in `docs/SPEC.md` (batches B0–B10). It is not published on PyPI. The licence has not been chosen yet (see [Licence](#licence)).

## Contents

- [Features](#features)
- [How it compares](#how-it-compares)
- [Quick start](#quick-start)
- [Installation](#installation)
- [Using the web interface](#using-the-web-interface)
- [Command-line reference](#command-line-reference)
- [HTTP API](#http-api)
- [Architecture](#architecture)
- [How indexing works](#how-indexing-works)
- [Query syntax](#query-syntax)
- [How ranking works](#how-ranking-works)
- [Benchmark](#benchmark)
- [Security model](#security-model)
- [Limitations](#limitations)
- [Development](#development)
- [Licence](#licence)

## Features

- Register a folder and index every `.pdf` and `.pptx` file in it, recursively.
- One search result per PDF page or PowerPoint slide, with its page or slide number and slide title.
- PowerPoint slide titles, body text, grouped shapes, tables and speaker notes are indexed as separate fields.
- Incremental indexing: unchanged files are not read again; modified, renamed, deleted and duplicate files are detected. A broken file is reported and the rest of the folder is still indexed.
- Bare-word queries ranked by BM25F; quoted phrases matched exactly; type (`pdf`/`pptx`) and file-name filters.
- A tokenizer for technical text: `C++`, `C#`, `TCP/IP`, `O(n log n)`, `B-tree` and similar tokens stay whole; other words are stemmed (`graphs` finds `graph`).
- Snippets with highlighted matches, and a per-term score explanation for every result.
- A local HTTP API (FastAPI) and a single-page web interface with no build step.
- The index survives restarts; an interrupted indexing run leaves a consistent index that the next run completes.
- A reproducible benchmark that compares BM25F with BM25, TF-IDF and term-overlap ranking on a judged corpus.

## How it compares

Local, offline, page-level search is not new:

- [Recoll](https://www.recoll.org/pages/features.html) (built on Xapian) does full-text search over many file formats, with phrase and proximity queries and previews.
- DocFetcher is an established open-source desktop content search tool.
- [Where Is My PDF](https://github.com/sinhsac/where-is-my-pdf) offers offline, BM25-ranked, page-level PDF search using SQLite FTS5.

Those tools support more formats and are more mature. SlideFind is a small, well-measured search engine, not a first. What it does differently:

- Its index and ranking code are its own and short enough to read (`slidefind/index`, `slidefind/ranking`).
- Slides are indexed with separate title, body, notes and document-title fields, and BM25F weights them.
- Every result carries per-term score explanations.
- Its tokenizer keeps technical tokens whole.
- It publishes an evaluation that compares four ranking methods on a judged corpus ([Benchmark](#benchmark)).

SlideFind has not been benchmarked against these tools.

## Quick start

Windows PowerShell, from a clone of this repository:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install .
.\.venv\Scripts\slidefind serve --db slidefind.db
```

Linux or macOS:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/slidefind serve --db slidefind.db
```

Open <http://127.0.0.1:8000/>. Under **Library**, paste the full path of a folder with PDF or PowerPoint files and choose **Add folder**; indexing starts by itself. When the indexing panel says *Completed*, go to **Search** and type a query.

## Installation

**Requirements:** Python 3.11 or newer, and Git to clone the repository. CI tests Python 3.11 and 3.12 on Ubuntu; the project is also tested on Windows 11 with Python 3.12. Every dependency is pinned in `pyproject.toml`.

| Install | Command (inside a virtual environment) | Use |
|---|---|---|
| Normal | `python -m pip install .` | Run SlideFind |
| Development | `python -m pip install -e ".[dev]"` | Run the tests, linters and benchmark |
| From a built wheel | `python -m pip wheel . --no-deps -w dist`, then `python -m pip install dist/slidefind-0.1.0-py3-none-any.whl` | Install on another machine without the source tree |

On Windows use `.\.venv\Scripts\python`; on Linux or macOS use `.venv/bin/python`. Installing needs internet access to download the dependencies. Running SlideFind afterwards does not.

The installed package contains the web interface and the database schema. The benchmark (`benchmarks/`) and the tests are not installed: run them from a clone.

Runtime dependencies: FastAPI, Pydantic, Uvicorn, pypdfium2 (PDF text), python-pptx (PowerPoint) and snowballstemmer (stemming). Development dependencies: pytest, ruff, mypy, httpx2 (FastAPI's test client) and ReportLab (generates the PDF test files and benchmark corpus).

## Using the web interface

Start the server (`slidefind serve`, see [Command-line reference](#command-line-reference)) and open `http://127.0.0.1:8000/`, or the port you chose. The page is served by the same server, so there is nothing else to install or configure, and it works offline. Use the address exactly as printed (`127.0.0.1` or `localhost`); other host names are refused.

**Add and index a folder (Library tab):**

1. Paste the folder's full path, for example `C:\Users\you\Documents\Lectures` or `/home/you/lectures`. Browsers can't give a local server a folder's location, so there is no folder picker.
2. Choose **Add folder**. With *Start indexing after adding* ticked, indexing starts at once.
3. The indexing panel shows progress (files done of files found), then the result. Files that could not be read are listed with the reason; the rest of the folder is still indexed.
4. Choose **Index** later to pick up changed, new or deleted files; only changed files are read. **Full re-index** re-reads everything.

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
| `slidefind serve: cannot open index database ...` | The `--db` path is a folder, is in a folder that does not exist, or is a file that is not a SlideFind index. |
| Port already in use | Start with another port: `slidefind serve --port 8001`. |

## Command-line reference

Commands that take paths accept Windows paths (`C:\Users\you\Slides`, `C:/Users/you/Slides`) and POSIX paths, including paths with spaces (quote them) and non-ASCII characters.

### `slidefind serve`

Runs the API and the web interface on `127.0.0.1`. `python -m slidefind.api serve` is the same command.

```text
slidefind serve [--db PATH] [--port N]
```

| Option | Meaning |
|---|---|
| `--db PATH` | Index database file, created if missing. Default: the `SLIDEFIND_DB` environment variable, or `slidefind.db` in the current folder. |
| `--port N` | Port, 1–65535. Default 8000. |

There is deliberately no `--host` option. Stop the server with Ctrl+C; Uvicorn shuts down cleanly. Exit codes: 0 after a normal stop; 2 for invalid arguments or an unusable `--db` (one-line message, nothing started); 3 if Uvicorn cannot start, for example because the port is in use.

### `python -m slidefind.indexing`

Indexes a folder without the server and prints the report. The folder is registered as a collection the first time; later runs are incremental.

```text
python -m slidefind.indexing DATABASE FOLDER [--full]
```

`--full` re-parses every file. Exit codes: 0 when the run finished (even if some files failed; they are listed); 2 if the folder is unavailable or the database cannot be opened.

```powershell
.\.venv\Scripts\python -m slidefind.indexing index.db "C:\Users\you\Lecture notes"
```

```text
collection 1: C:\Users\you\Lecture notes
discovered=4 unchanged=0 indexed=2 relinked=0 failed=1 duplicates=1 unsupported=0 removed=0 documents_deleted=0 complete=True
units=4
  parse_error: corrupt.pdf: 'corrupt.pdf' is not a valid PDF file; its content looks like unrecognised data
```

### `python -m slidefind.search`

Searches an existing index and prints each result with its snippet (matches in `[brackets]`) and term scores.

```text
python -m slidefind.search DATABASE COLLECTION_ID QUERY [--type pdf|pptx] [--name TEXT] [--limit N] [--offset N]
```

`--limit` is 1–50 (default 10). Exit codes: 0 on success (also when nothing matches); 2 if the database does not exist (it is not created), cannot be opened, the collection does not exist, or the query or options are invalid.

```powershell
.\.venv\Scripts\python -m slidefind.search index.db 1 '"priority queue" heap' --type pptx --limit 5
```

### `python -m benchmarks`

Runs from the repository root of a development install: `run`, `validate`, `compare`, `pool` and `make-corpus`. See [Benchmark](#benchmark) and `benchmarks/README.md`.

## HTTP API

Base path `/api`. Interactive documentation: `http://127.0.0.1:8000/api/docs` (Swagger UI; the page loads its scripts from cdn.jsdelivr.net, so it needs internet access) and `http://127.0.0.1:8000/api/openapi.json` (works offline).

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

Errors always look like `{"error": {"code": "not_found", "message": "collection 9 does not exist"}}`. Invalid parameters give 422 with code `invalid_request`. Indexing jobs are kept in memory: job IDs restart at 1 and old jobs are gone after a restart. The index itself persists.

Example session (PowerShell; on Linux or macOS use `curl` with `'` quoting):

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

This is the SPEC result shape plus `document_title` and `snippet.field`. Highlights are `[start, end)` offsets in Unicode code points into `snippet.text`. `paths` lists every file with identical content. Details are in `docs/decisions/api.md`.

## Architecture

```mermaid
flowchart LR
    UI["Web UI<br/>slidefind/web"] -->|HTTP /api| API["API<br/>slidefind/api"]
    CLI["CLIs"] --> IDX
    CLI --> SRCH
    API --> IDX["Indexing<br/>slidefind/indexing"]
    API --> SRCH["Search<br/>slidefind/search"]
    IDX --> PARSE["Parsing<br/>slidefind/parsing"]
    IDX --> ANA["Analysis<br/>slidefind/analysis"]
    SRCH --> ANA
    SRCH --> RANK["Ranking<br/>slidefind/ranking"]
    IDX --> STORE["Index storage<br/>slidefind/index"]
    SRCH --> STORE
    STORE --> DB[("SQLite file<br/>WAL, foreign keys")]
```

Each module has one job, and the boundaries are enforced by convention and review: only `slidefind/index` runs SQL; ranking is pure functions over statistics and postings; parsing knows nothing about tokens or storage; the API holds no search logic. Shared dataclasses and protocols are in `slidefind/models.py`.

| Module | Owns |
|---|---|
| `models` | Shared dataclasses and protocols (`ParsedDocument`, `Token`, `Posting`, `IndexReader`, ...) |
| `parsing` | PDF (pypdfium2) and PPTX (python-pptx) to pages and slides with fields |
| `analysis` | Text to tokens: normalization, technical tokens, positions, stems |
| `index` | Schema, writes in transactions, postings and statistics reads |
| `ranking` | BM25F, BM25, TF-IDF cosine and term-overlap scores |
| `indexing` | Folder scan, change detection, the indexing pipeline and background jobs |
| `search` | Query parsing, phrase filtering, ranking orchestration, snippets |
| `api` | HTTP routes, validation, error mapping, file serving, security checks |
| `web` | The browser interface (plain HTML, CSS and JavaScript modules) |

### Indexing pipeline

```mermaid
flowchart TD
    A["Registered folder"] --> B["Scanner: recursive walk,<br/>.pdf and .pptx, symlink checks"]
    B --> C{"Size, mtime and<br/>versions unchanged?"}
    C -->|yes| SKIP["Skip: not read"]
    C -->|no| D["SHA-256 of the file"]
    D --> E{"Identical content<br/>already indexed?"}
    E -->|yes| LINK["Link the file to the<br/>existing document"]
    E -->|no| F["Parser: one unit per<br/>page or slide, with fields"]
    F -->|error| FAIL["Report the file,<br/>unlink its old content"]
    F --> G["Analyzer: tokens with positions,<br/>exact and stemmed terms"]
    G --> H["Index writer: one transaction<br/>per document"]
    H --> DB[("SQLite: units, terms,<br/>postings, statistics")]
    SKIP --> CLEAN["Remove files that are gone<br/>and documents no file uses"]
    LINK --> CLEAN
    FAIL --> CLEAN
    H --> CLEAN
```

### Search pipeline

```mermaid
flowchart TD
    Q["Query string"] --> P["Query parser: quoted phrases,<br/>bare terms, stop words, 500-character limit"]
    P --> AN["Analyzer: the same tokens<br/>as at indexing time"]
    AN --> R["IndexReader: postings and<br/>collection statistics"]
    R --> PH["Phrase filter: consecutive<br/>positions in one field"]
    PH --> RK["BM25F ranker: per-term scores"]
    RK --> FIL["Type and name filters,<br/>then limit and offset"]
    FIL --> SN["Snippets: best 200-character<br/>window, highlight offsets"]
    SN --> OUT["Results: page or slide number,<br/>snippet, score, explanation"]
    OUT --> API2["API JSON"] --> UI2["Web UI"]
```

Design decisions and their reasons are recorded per module in `docs/decisions/` (`parsing.md`, `analysis.md`, `index.md`, `ranking.md`, `indexing.md`, `search.md`, `api.md`, `release.md`). The full specification and contracts are in `docs/SPEC.md`.

## How indexing works

Each run:

1. Scans the folder recursively for `.pdf` and `.pptx` files, in sorted order. Office lock files (`~$...`) and other types are counted as unsupported. Directory symlinks and junctions are not followed. A file symlink is used only if it points to a file inside the folder.
2. Skips a file whose size, modification time and parser and analyzer versions are unchanged, without reading it.
3. Otherwise hashes it (SHA-256). If identical content is already indexed with the same versions, the file is linked to it without parsing. This covers duplicates, renames and touched files.
4. Otherwise parses the file, analyzes every field and writes the document in one transaction.
5. Removes records of files that are gone, then any document no file links to.

A file that cannot be parsed or read is reported and unlinked at once, so its previous content stops being searchable immediately. Content still used by an identical file elsewhere in the folder is kept.

If the folder is missing or cannot be listed, the run stops before changing anything. A subfolder that cannot be read keeps its existing records.

Every document is written in its own transaction, so stopping SlideFind during indexing (even by killing the process) keeps every document finished so far and loses none of the earlier index. The next run skips those files and indexes the rest. Tests check that an incremental index equals a clean rebuild after modifications, renames, deletions, duplicates and interrupted runs.

Details are in `docs/decisions/indexing.md`.

## Query syntax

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

Details are in `docs/decisions/search.md`.

## How ranking works

Every page or slide (a *unit*) has up to four fields: `title` (slide title), `body`, `notes` (speaker notes) and `doc_title` (the document's title, repeated on every unit). SlideFind ranks units with BM25F, which combines the fields before saturating the term frequency:

```text
idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5))
wtf    = sum over fields f of  w_f * tf_f / (1 - b + b * len_f / avglen_f)
score  = sum over query terms t of  idf(t) * wtf / (k1 + wtf)
```

- `N` is the number of units in the collection and `df` the number of units containing the term.
- `tf_f` is the term's count in field `f`, `len_f` the field's length in tokens and `avglen_f` its average over all units (a missing field counts as length 0).
- Field weights `w_f`: title 2.5, doc_title 1.5, body 1.0, notes 0.7. Defaults `k1` = 1.2 and `b` = 0.75. These values were chosen before evaluation and have not been tuned.
- Bare terms are matched by stem; a phrase requires its exact words at consecutive positions in one field, and its words then add to the score like bare terms.

The explanation shown with each result is exactly this sum: one row per matched term with its `idf`, `wtf` ("Weighted TF") and score. For example, on the test fixtures `"priority queue" dijkstra` scores 0.6194 for one slide: `prioriti` 0.1832 + `queue` 0.1832 + `dijkstra` 0.2530.

The baselines in the benchmark use the same analyzer: BM25 is BM25F with the body field only; TF-IDF cosine uses document weight 1 + ln(tf) and query weight ln(N/df); term overlap counts distinct matched terms. A worked example with hand-computed values is in `docs/decisions/ranking.md`, and the ranking tests check those values to 4 decimal places.

## Benchmark

The benchmark indexes a 36-unit PDF and PPTX corpus written for this project (CC0-1.0), runs 49 queries through the real `SearchService`, and reports Precision@5, Recall@10, MRR and nDCG@10 for each ranking method. It also measures indexing and query time. It runs offline from the repository root of a development install:

```powershell
.\.venv\Scripts\python -m benchmarks validate
.\.venv\Scripts\python -m benchmarks run --out benchmarks\results\latest
.\.venv\Scripts\python -m benchmarks run --quick --out benchmarks\results\quick    # a few seconds
.\.venv\Scripts\python -m benchmarks compare benchmarks\results\quick benchmarks\results\latest
```

Each run writes `report.md`, `report.json` and CSV files to the output folder (default `benchmarks/results/<UTC time>/`, ignored by Git).

Output of `python -m benchmarks run` on 25 December 2026 (SlideFind 0.1.0 at commit `0b7d854`, Python 3.12.10, Windows 11, AMD64 with 12 logical CPUs; corpus SHA-256 `9be2ee4e…c754`), averaged over the 44 answerable queries:

| Method | precision@5 | recall@10 | reciprocal_rank | ndcg@10 |
|---|---|---|---|---|
| BM25F (production) | 0.4682 | 0.9311 | 0.9432 | 0.8685 |
| BM25 (body only) | 0.3773 | 0.7299 | 0.8295 | 0.7005 |
| TF-IDF cosine | 0.4818 | 0.9311 | 0.9318 | 0.8696 |
| Term overlap | 0.4773 | 0.9311 | 0.8977 | 0.8547 |

| Performance (same run) | Value |
|---|---|
| Full index of 12 files / 36 units, median of 3 | 281.6 ms |
| No-change re-index, median | 4.7 ms |
| Warm query latency (full search with snippets), median / p95 | 1.16 ms / 2.86 ms |
| 172 files / 516 units: full index median, warm query median | 3904 ms, 7.8 ms |
| Index size (36 units) | 208,896 bytes |

How to read these numbers:

- BM25F, which uses all four fields, scores clearly higher than body-only BM25 on this corpus. Body-only BM25 cannot see slide titles, document titles or speaker notes, and many answers are there.
- BM25F, TF-IDF and term overlap are within about 0.015 of each other on every metric. With 44 queries this difference is not meaningful, so the corpus does not show that BM25F is better than TF-IDF.
- Precision@5 is low partly by construction: many queries have fewer than 5 relevant units.
- The two failing queries are exact phrases whose wording differs from the text: `"shortest path"` (the corpus says "shortest paths") and `"graph search"`. Exact phrase matching is a deliberate trade-off.
- The query `the` (stop words only) returns 32 results instead of none, because a query made only of stop words searches for them.

The corpus is small and synthetic, and one person wrote both the corpus and the relevance judgments; the project owner has not reviewed them yet. `benchmarks/JUDGMENTS_REVIEW.md` lists every query with its judged units and grades for review. Method, metric definitions and limitations are in `benchmarks/README.md`.

## Security model

SlideFind is a single-user tool for your own computer. It has no accounts and no authentication, so it relies on being reachable only from the local machine:

- The server binds to `127.0.0.1` only; there is no option to listen on other interfaces.
- Requests must carry a `Host` header of `127.0.0.1` or `localhost`, which blocks DNS-rebinding attacks from web pages.
- No CORS headers are sent, so other web sites cannot read responses. Requests that change something (POST, PUT, PATCH, DELETE) marked by the browser as cross-site are refused with 403.
- Source files are served only by document ID, never by path, and only after resolving the path (including symlinks and junctions) and checking that it is still inside the registered folder.
- The web interface writes all document text with `textContent` (never as HTML) and stores nothing in the browser.
- Nothing is sent over the network: no telemetry, no external services. The only external resource is the optional Swagger UI page at `/api/docs`, which loads scripts from a CDN.

Anyone who can run programs as you on the same computer can use the API, as with any local server. Do not expose the port to a network (for example with a reverse proxy or port forwarding). Details and tests: `docs/decisions/api.md` and `docs/decisions/release.md`.

## Limitations

- **Formats:** PDF and PPTX only. No `.ppt`, `.docx`, TXT or Markdown yet.
- **No OCR:** scanned or image-only pages have no text. They are kept as empty units, and the indexing report lists a parser warning for them.
- **Matching:** no prefix, fuzzy or proximity search, and no query suggestions. Phrases must match word for word, so `"shortest path"` does not find "shortest paths" (bare words do, through stemming).
- **Language:** stemming and stop words are English.
- **PowerPoint:** a browser cannot open a PPTX file at a slide, so the interface shows the slide text and offers the file.
- **PDF viewers:** `#page=N` works only in viewers that support it.
- **Jobs:** one indexing job at a time; job history is kept in memory and lost on restart (the index is kept). PDF parsing is serial because PDFium is not thread-safe.
- **Scale:** measured up to 516 units in the benchmark; much larger collections have not been measured.
- **Single user, local only:** no authentication, by design (see [Security model](#security-model)).
- **Benchmark:** small synthetic corpus, one unreviewed assessor, and no comparison with other tools.
- **Release:** not published on PyPI; no licence chosen yet.

## Development

Set up a development install (see [Installation](#installation)), then run the checks through the virtual environment so they use the pinned tools:

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m mypy
.\.venv\Scripts\python -m benchmarks validate
```

On Linux or macOS, replace `.\.venv\Scripts\python` with `.venv/bin/python`. CI (`.github/workflows/ci.yml`) runs the same checks plus a quick benchmark run on Python 3.11 and 3.12 and uploads the benchmark report.

**Tests** are in `tests/`: `unit/` per module, `integration/` (indexing to API end to end, crash recovery, security, the CLIs, the web UI), `benchmark/` and `web/` (the UI's own browser test pages). Two tests in `tests/integration/test_web_ui.py` run those pages in headless Chrome or Edge. They find the browser on `PATH` or in the usual Windows install folders, or use the `SLIDEFIND_BROWSER` environment variable (the full path to the browser). Without a browser they are skipped locally; on CI (where `CI` is set) a missing browser fails them. Tests that need symbolic links are skipped on Windows accounts that cannot create them.

**Fixtures** in `tests/fixtures/` are generated and committed:

- `sample.pdf`: one text page and one empty page.
- `sample-duplicate.pdf`: a byte-identical copy of `sample.pdf`.
- `sample.pptx`: a titled slide with body text, a table and speaker notes, followed by a slide without a title placeholder.
- `corrupt.pdf`: invalid PDF content for parser error tests.

Regenerate them with `.\.venv\Scripts\python tests\fixtures\make_fixtures.py`. The PDFs are byte-reproducible; `sample.pptx` is not, because python-pptx writes timestamps, so regenerating it shows a change in Git. Tests check its content, not its bytes, and the committed copy is the reference. In-memory test doubles are in `tests/fakes.py` (for example `FakeIndexReader`).

**Contracts:** `slidefind/models.py`, `slidefind/index/schema.sql` and `slidefind/api/schemas.py` are frozen by `docs/SPEC.md`; changing them needs the project owner's approval. The schema enables WAL mode and foreign keys; every SQLite connection must also run `PRAGMA foreign_keys=ON`, because SQLite stores that setting per connection (`slidefind/index/connection.py` does this).

**Repository layout:**

```text
slidefind/          the installed package (modules described under Architecture)
  index/schema.sql  database schema
  web/              index.html, style.css, app.js and modules
tests/              unit/, integration/, benchmark/, web/, fixtures/, fakes.py
benchmarks/         python -m benchmarks: corpus, queries.csv, qrels.csv, reports
docs/
  SPEC.md           specification, contracts and batch plan
  decisions/        design decisions per module
  handoffs/         notes from each development batch (B0–B10)
  RELEASE_CHECKLIST.md
```

## Licence

No licence has been chosen for SlideFind's code yet; the choice is waiting for the project owner. Until a licence file is added, the code is not licensed for reuse. The benchmark corpus in `benchmarks/corpus/` was written for this project and is released as CC0-1.0. Runtime dependencies use permissive licences (MIT, BSD-3-Clause, Apache-2.0); see their package metadata.
