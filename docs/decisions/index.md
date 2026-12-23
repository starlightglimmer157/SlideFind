# Index storage decisions (B3)

Status: implemented in `slidefind/index/`. `schema.sql` and `slidefind/models.py` are unchanged.

## Boundaries

`slidefind/index/` is the only package that imports `sqlite3` or runs SQL. A test walks every module under `slidefind/` and fails if any other package imports `sqlite3`. Another test fails if the index package imports analysis, parsing, ranking, search, indexing, the API or the stemmer. The writer receives an `Analyzer` as an argument; it never tokenizes on its own.

```text
slidefind/index/
  schema.sql      frozen DDL from B0
  codec.py        delta + varint position lists
  connection.py   connect(), schema setup, transactions, parameter batching, errors
  writer.py       SqliteIndexWriter (IndexWriter protocol), make_fingerprint()
  reader.py       SqliteIndexReader (IndexReader protocol)
  repository.py   Repository: collections, files, documents, unit text
  store.py        IndexStore: one connection with its reader, repository and writers
```

## Connections

- `connect(path)` opens SQLite with `isolation_level=None`. Python's implicit transactions are therefore off, and every transaction is explicit (`BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`).
- On every connection it runs `PRAGMA busy_timeout=5000` and `PRAGMA foreign_keys=ON`, then reads `PRAGMA foreign_keys` back and raises if it is not 1. It also sets `PRAGMA journal_mode=WAL` and raises if WAL cannot be enabled (`:memory:` is exempt; it reports `memory`).
- `synchronous` is left at SQLite's default (FULL), so committed documents survive power loss.
- A connection is used only by the thread that opened it; Python's `sqlite3` enforces this. `IndexStore` wraps one connection, so the B5 worker thread opens its own store.

## Schema setup

- A new, empty database gets `schema.sql` applied once, inside one `BEGIN IMMEDIATE ... COMMIT`, so a crash cannot leave half a schema.
- The two `PRAGMA` lines are stripped from the script before it runs, because SQLite refuses to change the journal mode inside a transaction. They are applied by the connection code instead.
- A test compares `sqlite_master` of a store-created database with a database made by running `schema.sql` directly. They are identical.
- An existing database with all seven tables is used as is. Any other existing tables (a partial schema, or another program's database) cause a `StorageError`, and nothing is modified.
- There is no schema version marker. `PRAGMA user_version` was not used, to avoid writing anything the frozen schema does not define.

## Position codec

- Positions per (term, unit, field) are strictly increasing integers.
- Stored as deltas (the first value as is), each delta as an unsigned LEB128 varint: seven bits per byte, low bits first, high bit set on every byte but the last. `[3, 7, 8, 300]` → deltas `3 4 1 292` → bytes `03 04 01 A4 02`. Consecutive positions cost one byte each.
- An empty list is `b""`. Values are unbounded (tested up to 2^63).
- Encoding rejects negative or non-increasing input with `ValueError`. Decoding rejects a truncated final varint.

## Writing a document

`upsert_document(collection_id, content_hash, doc, analyzer)`:

1. Builds the fingerprint (below). Raises `ValueError` if no parser version is configured for `doc.file_type`.
2. Analyzes every field of every unit **before** opening the transaction. A failing analyzer cannot leave partial data, and the write lock is held only for the SQL. Unknown field names raise `ValueError`.
3. Opens one `BEGIN IMMEDIATE` transaction for the whole document.
4. If `(collection_id, content_hash)` exists, updates the document row in place and deletes its units, which cascades to `unit_fields` and `postings`. The document id is kept, so files linked to it stay linked. Otherwise it inserts a new row. An unknown collection raises `NotFoundError`.
5. Inserts units. It stores a `unit_fields` row only for fields whose text is non-empty. The B1 parsers pass all four fields with `""` for empty ones; those are not stored.
6. Gets or creates term ids (`INSERT OR IGNORE`, then batched `SELECT`), and inserts one posting per (term, unit, field) with the encoded positions.
7. Deletes terms that the old version used and that now have no postings.
8. Commits. Any exception rolls the whole transaction back and is re-raised.

Postings are grouped by (space, term, field), with one row per unit:

- `exact` space: term = `token.exact`
- `stem` space: term = `token.stem`

Every token produces a posting in both spaces, even when `stem == exact`.

Positions for one (space, term, field) are de-duplicated. With the B2 analyzer a term never repeats at one position, so this changes nothing there. A different analyzer that emitted duplicates would get a term frequency counting distinct positions.

**Field length** is the number of distinct positions among the field's tokens, not the number of tokens. Compound tokens such as `tcp/ip` share a position with their first part and do not add to the length (SPEC: "length counts word positions, not the extra compound tokens").

### Fingerprint

The `IndexWriter` protocol has no fingerprint argument, but `documents.fingerprint` is NOT NULL and the SPEC defines it as parser version + analyzer version. `SqliteIndexWriter` therefore takes `parser_versions: Mapping[str, str]`, keyed by `ParsedDocument.file_type`. It stores `make_fingerprint(parser_versions[doc.file_type], analyzer.version)`, which is `"<parser>+<analyzer>"`.

B5 calls the same `make_fingerprint` to decide whether a file can be skipped. No contract change was needed.

## Deleting

- `delete_document(id)` deletes the document row. The schema cascades to units, `unit_fields` and postings, and sets `files.document_id` to NULL. Terms that only this document used are deleted in the same transaction. Deleting a missing id does nothing.
- `Repository.delete_unreferenced_documents(collection_id)` deletes the collection's documents that no file row links to. This is SPEC incremental step 5. It uses `NOT IN (SELECT document_id ... WHERE document_id IS NOT NULL)`. The `IS NOT NULL` is required: one NULL in a `NOT IN` list makes the whole condition NULL and would delete nothing. Files that failed to parse have a NULL `document_id`.
- Terms are global across collections (`UNIQUE(space, term)`). Only terms with no postings left anywhere are deleted.

Tests check after every scenario that there are no orphans: no units without a document, no fields or postings without a unit, no postings without a term, no terms without postings, no file linked to a missing document, and an empty `PRAGMA foreign_key_check`.

## Reading

- `stats(collection_id)` returns `unit_count` (units of all documents in the collection) and `avg_field_len[f] = sum of stored lengths of f / unit_count` for all four fields. A unit with no row for a field counts as 0, as the SPEC requires. Blank pages count as units. An empty or unknown collection gives 0 units and 0.0 averages.
- Identical files share one document (unique on collection plus hash), so their units are counted once.
- `postings(collection_id, term, space)` joins terms → postings → units → documents and filters by collection. Ordered by unit id, then field. Document frequency is not stored; ranking derives it from the returned list (SPEC).
- `field_lengths(unit_ids)` returns, for each requested unit that exists, all four fields with 0 for missing ones. Unknown ids are omitted. Duplicates in the input are ignored.
- `IndexStore.snapshot()` wraps reads in one `BEGIN DEFERRED` read transaction. Under WAL, every read inside sees the same committed state, so statistics and postings for one search come from one index version even while B5 commits documents. Tested with two connections.

The postings query plan uses only index lookups: the `terms` unique index, the `postings` primary key prefix, then the `units` and `documents` primary keys.

## Parameter batching

Every query with an `IN (...)` list is split into chunks. Chunk size is `min(500, SQLite limit - 8)`, where the limit is read from the connection (`getlimit(SQLITE_LIMIT_VARIABLE_NUMBER)`, 32,766 on this build). The 8 leaves room for the query's other parameters.

- One test requests field lengths for more ids than the real limit.
- Another lowers the connection's limit to 12 and runs every batched operation: field lengths, units, unit text, documents, paths, file deletion, orphan cleanup, term lookup and term cleanup.

Bulk inserts use `executemany`, which binds one row at a time and has no such limit.

## Transactions and crash safety

- One transaction per document write and per repository write. A nested `transaction()` becomes a savepoint, so an inner failure rolls back only the inner work.
- **Rollback test:** a failure injected after the old units were deleted and new ones inserted leaves the old version: same row counts, same unit ids, no connection left in a transaction.
- **Crash test** (`tests/integration/test_index_crash.py`): a child process starts replacing a document and is killed with the transaction open. Reopening shows the old version, no orphans, and `PRAGMA integrity_check` = `ok`.

## Errors

| Error | When |
|---|---|
| `StorageError` | database cannot be opened, is not a SlideFind index, or WAL or foreign keys are unavailable |
| `NotFoundError` (`StorageError`, `LookupError`) | unknown collection or document in a write or `get_*` call |
| `AlreadyExistsError` (`StorageError`) | `add_collection` with a root that is already registered |
| `ValueError` | unknown field name, no parser version for the file type, empty file status, linking a file to another collection's document, invalid positions |

Other SQLite failures are not wrapped and propagate as `sqlite3` exceptions. Examples are a disk-full error, or "database is locked" after the 5-second busy timeout.

## Known limitations

- **No index on `files.document_id`.** The frozen schema does not have one, and none is added for the MVP. See "Decision: no index on files(document_id) for the MVP" below.
- **Unit and document ids can be reused.** The schema has no `AUTOINCREMENT`. SQLite gives a new row the highest existing id + 1, so an id is reused only after the row with the highest id was deleted. Do not keep unit ids across index changes; within one `snapshot()` they are stable. The API (B7) addresses documents by id, so a client holding an old URL for a deleted document could, in that case, open a different document. This is not a data-integrity problem.
- **Statistics are computed on every call** with two aggregate queries over the collection's units. They are not cached and not measured on large collections.
- **Documents not linked to any file are still searchable** until `delete_unreferenced_documents` runs. This happens between B5's upsert and relink steps, and for stale content before step 5. The reader does not hide them, because without an index on `files.document_id` that check would be slow on every posting. B5 must call `delete_unreferenced_documents` after unlinking a file that failed to parse, so stale content does not stay searchable.
- **Collection roots are stored exactly as given.** Path normalization belongs to the caller.
- **`find_unit` returns the first unit** if a document has repeated unit numbers. The parsers never produce repeats.
- Python 3.11 and 3.12 are covered by CI. `Connection.getlimit` needs Python 3.11 or later, which matches `requires-python`.

## Decision: no index on files(document_id) for the MVP

Reviewed before merging B3. The proposal was `CREATE INDEX files_document ON files(document_id);`.

**Where the column is used:**

| Operation | How `files.document_id` is used | Without an index |
|---|---|---|
| `document_paths(ids)` (B6, once per results page) | `WHERE document_id IN (...)` | one scan of `files` per batch of up to 500 ids |
| Deleting a document (`ON DELETE SET NULL`) | SQLite finds child rows | one scan of `files` per deleted document |
| `delete_unreferenced_documents` | `NOT IN (SELECT document_id FROM files ...)` | the subquery is materialized once, but each deleted document still triggers the `ON DELETE SET NULL` scan |
| `list_files`, `get_file` | `LEFT JOIN documents ON d.id = f.document_id` | unaffected: joins on the documents primary key |

**Measured** on this machine (Python 3.12.10, SQLite 3.49.1), using the B3 code unchanged. The index was created only in throwaway databases for comparison. Times are in milliseconds, best of 5 runs (orphan cleanup: one run).

| Files | Index | `document_paths` for 50 docs | delete 1 document | clean up 100 unreferenced documents |
|---|---|---|---|---|
| 1,000 | no | 0.18 | 1.46 | 16.6 |
| 1,000 | yes | 0.09 | 1.41 | 2.9 |
| 10,000 | no | 1.61 | 2.94 | 135 |
| 10,000 | yes | 0.17 | 2.06 | 14.3 |
| 100,000 | no | 22.1 | 28.3 | 2,699 |
| 100,000 | yes | 0.14 | 1.59 | 112 |

**Decision:** not needed for the MVP.

- The MVP indexes one person's folder of slides and papers, which is likely hundreds to a few thousand files.
- At 10,000 files the per-search cost is under 2 ms. Deletions happen only in an indexing job, at about 1.35 ms per removed document.
- The index would change the frozen schema, which needs owner approval.
- Nothing is incorrect without it. The cost is time only, and grows linearly with the number of files.

**Revisit** if collections reach tens of thousands of files, or if B9's performance report shows indexing jobs slowed by deletions. At 100,000 files, removing 1,000 documents would take roughly 27 s without the index. The change would be `CREATE INDEX IF NOT EXISTS files_document ON files(document_id);`, which is safe to run on existing databases.

## Review of the other limitations before merge

None of the limitations above is a correctness or data-integrity blocker:

- **Id reuse:** ids are reused only after the highest id is deleted. It affects stale external references at most, not stored data.
- **Statistics per call:** a performance question only.
- **Unlinked documents searchable until cleanup:** a sequencing rule for B5 (clean up after unlinking), not a storage defect.
- **Roots stored as given:** a caller responsibility; B5 and B7 normalize paths.
- **`find_unit` with repeated numbers:** the parsers never produce repeated numbers.
