# Indexing decisions (B5)

Status: implemented in `slidefind/indexing/`. B0 contracts, `schema.sql` and the B1–B4 interfaces are unchanged.

## Boundaries

```text
slidefind/indexing/
  scanner.py    recursive folder scan, symlink and containment checks (no file contents read)
  pipeline.py   Indexer: change detection, hashing, parse, write, relink, cleanup
  jobs.py       JobManager: one background job at a time, each on its own connection
  __main__.py   python -m slidefind.indexing <db> <folder> [--full]
```

The pipeline coordinates existing components:

| Need | Provided by |
|---|---|
| File to `ParsedDocument` | `ParserRegistry.parse` (B1) |
| Text to tokens | the `Analyzer` passed in (B2's `TextAnalyzer` in practice), called by the B3 writer |
| Storage, one transaction per document | `IndexStore`, `SqliteIndexWriter`, `Repository` (B3) |
| Fingerprint | `make_fingerprint(parser.version, analyzer.version)` (B3) |

The package contains no SQL, no ranking and no tokenization. A test parses its imports and fails if it imports `sqlite3` or `slidefind.ranking`. Only `__main__.py` imports `slidefind.analysis`, to choose the analyzer for the command line. `Indexer` takes any object satisfying the `Analyzer` protocol.

## Paths

- **Collection root:** stored as given by whoever registers it (B7, or the CLI, which stores the resolved path). Every run resolves it again with `Path.resolve(strict=True)`.
- **`files.path`:** the path relative to the resolved root, with `/` separators on every platform. That keeps records portable and makes "is this inside the root" a string-prefix check on path segments.
- **Serving files (B7):** join the root and `files.path`, resolve the result, and check that it is still inside the root.

## Scanner

`scan_folder(root, registry) -> ScanResult`

- **Root checks:** a missing root, a root that is not a directory, or a root that cannot be listed raises `RootUnavailableError` before anything is read or written.
- **Order:** directories are listed in name order (depth first), and the returned files are sorted by relative path. Two scans of the same tree are equal; a test checks this.
- **What counts as supported:** supported files are those for which `registry.parser_for(path)` returns a parser. Everything else, including Office lock files `~$...`, goes into `unsupported`. Unsupported files are not errors and get no file record.
- **Metadata:** size and `st_mtime_ns` come from `os.stat`, following file symlinks.
- **Symlinks and junctions:**
  - Directory symlinks and Windows junctions are never descended into (`symlink_directory_not_followed`, or `symlink_escape` if they point outside the root).
  - Every directory that is descended into is resolved again and must be inside the root and not already visited. That guards against loops and against escapes through other reparse points.
  - A file symlink is used only if its target is a regular file inside the root. It is indexed under the link's own path, and identical content becomes one shared document.
  - Links pointing outside the root are reported as `symlink_escape` and skipped. Broken links are reported as `broken_symlink`.
- **Unreadable parts of the tree:**
  - A subdirectory that cannot be listed, or a file whose metadata cannot be read, is reported (`unreadable_directory` / `unreadable_file`) and added to `ScanResult.protected`.
  - Index records at or under a protected path are kept, because the file is not known to be gone. The report then says `complete=False`.
  - An unreadable file counts as `failed`. An unreadable directory is reported only, since its file count is unknown.

## Change detection (the SPEC's six steps)

For each scanned file, in path order, with `fingerprint = make_fingerprint(parser.version, analyzer.version)` for that file's parser:

| Step | Condition | Action | Counted as |
|---|---|---|---|
| 2 | record has the same size and mtime, status `indexed`, and its document's fingerprint equals `fingerprint` | nothing; the file is not opened | `unchanged` |
| 2 | record has the same size and mtime and status `error` | nothing; reported as `still_failing` with the stored error | `failed` |
| 3 | otherwise | compute SHA-256 (streamed in 1 MiB chunks), then re-check size and mtime | |
| 3 | a document with this hash exists in the collection and has `fingerprint` | link the file to it, no parsing | `relinked` |
| 4 | otherwise | parse; re-check size and mtime; `upsert_document` (writes and analyzes in one transaction); link the file | `indexed` |
| 6 | reading, parsing or storing fails | record the error, unlink, delete unreferenced documents now | `failed` |
| 5 | after all files | delete records of vanished files, then documents no file links to | `removed`, `documents_deleted` |

Notes:

- **Size and mtime are only a shortcut.** If they differ, the file is hashed, so a touched file with the same bytes is relinked, not re-parsed. If they match, the SPEC's skip rule applies: a content change that keeps both size and mtime is not detected. That would need a tool that restores mtime. `full=True` re-reads everything.
- **The fingerprint check uses the linked document's fingerprint** (`FileRecord.fingerprint`, joined by B3). A parser or analyzer version change therefore makes every affected file fail step 2, get hashed, and get re-parsed. Identical copies are then relinked to the freshly written document without parsing again.
- **Previously failed files are not retried while unchanged.** The SPEC requires that "a second run with no changes parses nothing". The `files` table has no column to record which parser version a failure happened under, so a parser upgrade does not automatically retry failed files. Changing the file, or running with `full=True`, retries them.
- **Files that change while being read:** size and mtime are checked again after hashing and after parsing. If they changed, nothing is written for the file and its record keeps the old size and mtime, so the next run sees the change and retries (`changed_during_read`, counted as `failed`). Its previous content stays as it was for this run.

## Duplicates

- `documents` is unique on (collection, content hash). Identical files therefore always share one document: one set of units, terms and postings, counted once in statistics (B3).
- The first file in path order with a given content is parsed and written. Later identical files are relinked by hash without parsing.
- `IndexReport.duplicates` is computed after the run as Σ(files linked to a document − 1). It is the number of files whose content is identical to another file in the collection, independent of processing order.
- Deleting one duplicate removes only its file record: the document is still referenced. Deleting the last one makes the document unreferenced, so it is deleted in step 5 together with its now-unused terms.
- A full run (`full=True`) parses each distinct content once: a file is relinked only to a document written earlier in the same run.

## Failures and stale content

**The B3 problem.** B3 documented that an unlinked document stays searchable until `delete_unreferenced_documents` runs, and asked B5 to clean up after unlinking.

**How B5 addresses it.** In `_fail`, immediately after a file is marked `error` with `document_id=None`, `delete_unreferenced_documents(collection_id)` runs. There is no wait for the end of the job.

- If no other file links to the old document, its units, text, postings and unused terms are deleted at that moment.
- If an identical file still links to it, the document is kept and remains searchable through that file only.

The same immediate cleanup runs when a file is relinked away from its old document, for example when it was modified into new content. The old version therefore never sits next to the new one for the rest of the run. A test checks that the old content is gone from search inside the progress callback right after the failing file, before the run continues.

**What counts as a failure.** Every step-6 failure is recorded on the file row (`status="error"`, `error=<readable message>`) and reported in `IndexReport.issues`:

| Kind | Cause |
|---|---|
| `parse_error` | B1 raised `ParseError`: corrupt, encrypted, zero bytes, wrong content, or too large |
| `read_error` | the file could not be opened for hashing |
| `storage_error` | the B3 write raised. The writer's transaction rolled back, so nothing of that document is stored. |

**What happens next.** One failing file never stops the run: the next file is processed normally. Storage errors are caught per file for the same reason. If every file hits the same broken database, every file is reported as failed.

## Cleanup and safety

- **Nothing destructive happens before the scan succeeds.** A `RootUnavailableError` aborts the run with nothing written.
- **Vanished files are removed only after all files are processed,** and only if they are not under a protected (unreadable) path. Just before deleting, the root is checked again. If it became unavailable during the run (for example an unplugged drive), no records are removed, the report says `complete=False`, and a `root_unavailable` issue is added.
- **The run ends with `delete_unreferenced_documents`.** This also removes documents left behind by an interrupted earlier run, which can happen if the process died between writing a document and linking its file.

## Transactions and interruption

- **Each document write is one B3 transaction** (`upsert_document`). Each file record update is another (`put_file`), and each cleanup is another.
- **No transaction spans files.** A crash can stop a run between files, or between writing a document and linking its file. The next run sees the unlinked document as unreferenced and deletes it, and re-processes the files whose records were not updated.
- **Tests:**
  - A run interrupted after two files, then run again, produces the same index as a clean rebuild.
  - A failure injected inside the writer's transaction leaves no units or terms of that document behind.

## Jobs and progress

`JobManager(db_path, registry_factory, analyzer_factory)` runs `Indexer.run` in a daemon thread named `slidefind-index-<id>`.

- **One job at a time, across all collections.** `start` raises `JobConflictError` while a job is pending or running. It raises `NotFoundError` for an unknown collection, checked before the job is created.
- **Each job has its own connection.** The worker opens its own `IndexStore` on `db_path`, because SQLite connections cannot cross threads. `":memory:"` is rejected, because each connection to it would be a separate database. The registry and analyzer are created inside the worker thread.
- **States:** `pending` → `running` → `completed`, or `failed` when the run raises, for example when the root is unavailable. A failed job leaves the index in its last committed state.
- **Status snapshots:** `JobStatus` is immutable. Its first seven fields match the API's `JobResponse`:

| Field | Meaning |
|---|---|
| `id` | job id |
| `state` | one of the states above |
| `total` | supported files discovered, set once the scan is done |
| `done` | files processed, any outcome |
| `skipped` | unchanged files |
| `failed` | failed files |
| `errors` | `"path: message"` lines, at most 1,000 |

  Further fields: `indexed`, `relinked`, `duplicates`, `unsupported`, `removed`, `documents_deleted`, `complete`, `current` (the path being processed), `issues` (structured), and timestamps.
- **Errors vs warnings:** `errors` lists failures and safety rejections. Parser warnings such as `image_only_page`, and directory links that were not followed, stay in `issues` only.
- **Progress:** `Indexer.run` calls `on_progress` with a copy of the report after the scan, before each file (with `current` set), after each file, and at the end.
- **Jobs are in memory.** The schema has no jobs table, so job history is lost when the process exits. Job ids restart at 1.

## Known limitations

- **Edits that keep size and mtime are not detected.** A content change that preserves both is skipped (SPEC step 2). Use `full=True`.
- **Failed files are not retried after a parser upgrade** until they change or a full run is made (no column for the failure's fingerprint).
- **No cross-file transaction.** An interruption leaves a partly updated collection until the next run, which converges to the same result as a clean rebuild (tested).
- **One job at a time globally,** not one per collection, which is the simplest reading of the SPEC. Jobs cannot be cancelled.
- **Storage errors are per file.** A broken database makes every remaining file fail one by one rather than aborting at the first error.
- **Symlink tests skip on Windows without symlink privilege.** The equivalent Windows junction test runs there. CI on Linux runs the symlink tests.
- **Hashing reads each changed file once and parsing reads it again.** The parsers take a path, not bytes. The re-check of size and mtime after parsing catches a file replaced between the two reads.
- **Rescan cost.** A full scan stats every file on every run. There is no file-system watching.
