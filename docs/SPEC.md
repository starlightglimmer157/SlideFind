SlideFind: Architecture, Contracts and Agent Batches
Vaish · 22 December 2026
How to use this
Save this doc in the repository as docs/SPEC.md before any agent starts. Run batch B0 alone, review and merge it, then hand out the others in the order given in the batch plan. Every agent gets the common preamble plus one batch prompt. Where code and spec disagree, the spec wins until you change it.
Product requirements
SlideFind indexes a local folder and returns ranked pages and slides, not just filenames. It runs offline with no API key.
MVP scope:
• Register a folder; recursively index PDF and PPTX.
• Keep page and slide boundaries and titles; detect unchanged, modified, deleted and duplicate files.
• Persistent positional inverted index written by us; BM25 and field-aware BM25F.
• Bare terms and quoted phrases, snippets with highlights, score explanations.
• FastAPI API, small web UI, automated tests, reproducible benchmark.
TXT and Markdown are a small follow-up parser. Out of MVP: OCR, vectors, LLM answering, table extraction, query suggestions.
Positions are in the MVP: adding them later would change the schema and force a full reindex.
Similar tools and differentiation
This is a quick scan, not a market survey.
• Recoll (built on Xapian) already does full-text search over many formats with phrase and proximity queries and previews: https://www.recoll.org/pages/features.html
• DocFetcher is an established open-source desktop content search tool.
• Where Is My PDF offers offline, BM25-ranked, page-level PDF search using SQLite FTS5: https://github.com/sinhsac/where-is-my-pdf
So local, offline, BM25, page-level search is not new. What SlideFind can honestly claim: its own readable index and ranking code, slide-aware fields, per-term score explanations, a technical-token analyzer, and a published evaluation comparing ranking methods. Present it as a well-measured search engine, not as a first.
Technology decisions
Area	Choice	Reason
Language	Python 3.11+	Fast to build, good parsers
PDF	pypdfium2	Permissive licence; PyMuPDF is AGPL or commercial. PDFium is not thread-safe, so parse serially
PPTX	python-pptx	Slides, titles, tables, notes
Storage	SQLite (stdlib sqlite3), no FTS	Transactions and crash safety; term mapping, postings, phrase matching and ranking stay ours
Stemming	snowballstemmer	Supporting algorithm, not the core
API	FastAPI, Pydantic, Uvicorn	Typed contracts
Frontend	Plain HTML, CSS, JS	No build step
Tests and quality	pytest, ruff, mypy	Enough, no more
A custom binary index format was rejected for v1: incremental deletes, crash recovery and compaction would take over the project. It can later sit behind the same IndexReader interface.
Architecture and data flow
INDEXING
folder -> scanner -> change detector -> parser -> ParsedDocument
       -> analyzer -> index writer -> SQLite

SEARCH
query -> query parser -> analyzer -> IndexReader -> candidates
      -> phrase filter -> ranker -> top K -> snippets -> API -> UI
Module	Owns	Must not
models	Shared dataclasses and Protocols	Import other modules
parsing	File to ParsedDocument	Tokenize or touch the database
analysis	Text to tokens	Know about files or storage
index	Schema, reads and writes	Score
ranking	Scores from statistics and postings	Run SQL
indexing	Scan, change detection, jobs	Parse or score itself
search	Query parsing, phrases, snippets, orchestration	Run SQL
api	HTTP, validation, file serving	Hold search logic
Data contracts
# slidefind/models.py  (frozen after B0)
from dataclasses import dataclass
from typing import Literal, Protocol, Sequence, Mapping
from pathlib import Path

FieldName = Literal["doc_title", "title", "body", "notes"]
Space = Literal["exact", "stem"]
UnitKind = Literal["page", "slide"]

@dataclass(frozen=True)
class ParsedUnit:
    number: int                      # 1-based page or slide
    kind: UnitKind
    fields: Mapping[FieldName, str]  # missing field = empty

@dataclass(frozen=True)
class ParsedDocument:
    file_type: Literal["pdf", "pptx"]
    title: str                       # metadata title, else filename stem
    metadata: Mapping[str, str]
    units: Sequence[ParsedUnit]
    warnings: Sequence[str]

@dataclass(frozen=True)
class Token:
    exact: str
    stem: str
    position: int                    # per field, from 0
    start: int                       # offsets into the ORIGINAL string
    end: int

class Parser(Protocol):
    extensions: frozenset[str]
    version: str
    def parse(self, path: Path) -> ParsedDocument: ...  # raises ParseError

class Analyzer(Protocol):
    version: str
    def analyze(self, text: str) -> list[Token]: ...

@dataclass(frozen=True)
class Posting:
    unit_id: int
    field: FieldName
    positions: tuple[int, ...]       # tf == len(positions)

@dataclass(frozen=True)
class CorpusStats:
    unit_count: int
    avg_field_len: Mapping[FieldName, float]

class IndexReader(Protocol):
    def stats(self, collection_id: int) -> CorpusStats: ...
    def postings(self, collection_id: int, term: str, space: Space) -> list[Posting]: ...
    def field_lengths(self, unit_ids: Sequence[int]) -> Mapping[int, Mapping[FieldName, int]]: ...

class IndexWriter(Protocol):
    def upsert_document(self, collection_id: int, content_hash: str,
                        doc: ParsedDocument, analyzer: Analyzer) -> int: ...
    def delete_document(self, document_id: int) -> None: ...

@dataclass(frozen=True)
class TermScore:
    term: str
    idf: float
    weighted_tf: float
    score: float

@dataclass(frozen=True)
class ScoredUnit:
    unit_id: int
    score: float
    terms: tuple[TermScore, ...]

class Ranker(Protocol):
    def rank(self, stats: CorpusStats,
             postings: Mapping[str, Sequence[Posting]],
             lengths: Mapping[int, Mapping[FieldName, int]]) -> list[ScoredUnit]: ...
Text analysis
Pipeline: map superscripts (n² to n^2), NFKC normalize, join words hyphenated across line breaks, scan with ordered regex rules, casefold, stem. Offsets must map back to the original text.
Input	Exact tokens	Rule
C++, C#	c++, c#	Protected
A*	a*	Only a standalone capital followed by *
O(n log n)	o(nlogn), o, n, log, n	Canonical compound plus parts
TCP/IP	tcp/ip, tcp, ip	Compound plus parts
x_i, 3.14	x_i, 3.14	Keep whole
Dijkstra's	dijkstra	Drop possessive
Parts take consecutive positions; a compound shares the first part’s position. Later words continue after the last part.
• Keep stop words in the index, so phrases and A* survive. At query time, drop them from bare terms unless nothing else remains.
• Stem only alphabetic tokens of 4 or more letters that are not on a protected list (dbms, bayes, and so on). Never decide by letter case, or queries and documents will disagree.
• Each term is indexed in two spaces: exact for quoted phrases, stem for bare terms.
• No automatic abbreviation expansion in v1.
Index and persistence
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;      -- on every connection

CREATE TABLE collections(id INTEGER PRIMARY KEY, root TEXT UNIQUE NOT NULL);
CREATE TABLE documents(id INTEGER PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
  content_hash TEXT NOT NULL, fingerprint TEXT NOT NULL,
  file_type TEXT NOT NULL, title TEXT NOT NULL, metadata TEXT NOT NULL,
  UNIQUE(collection_id, content_hash));
CREATE TABLE files(id INTEGER PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
  document_id INTEGER REFERENCES documents ON DELETE SET NULL,
  path TEXT NOT NULL, size INTEGER, mtime_ns INTEGER,
  status TEXT NOT NULL, error TEXT, UNIQUE(collection_id, path));
CREATE TABLE units(id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES documents ON DELETE CASCADE,
  number INTEGER NOT NULL, kind TEXT NOT NULL);
CREATE TABLE unit_fields(unit_id INTEGER REFERENCES units ON DELETE CASCADE,
  field TEXT, text TEXT NOT NULL, length INTEGER NOT NULL,
  PRIMARY KEY(unit_id, field));
CREATE TABLE terms(id INTEGER PRIMARY KEY, space TEXT, term TEXT,
  UNIQUE(space, term));
CREATE TABLE postings(term_id INTEGER REFERENCES terms,
  unit_id INTEGER REFERENCES units ON DELETE CASCADE,
  field TEXT, positions BLOB NOT NULL,
  PRIMARY KEY(term_id, unit_id, field)) WITHOUT ROWID;
CREATE INDEX postings_unit ON postings(unit_id);
CREATE INDEX units_document ON units(document_id);
• The inverted index is (space, term) to a postings list. Positions are delta-encoded varints.
• Document frequency is derived at query time from the loaded postings, so it cannot drift.
• length counts word positions, not the extra compound tokens.
• One transaction per document: a crash leaves the old or new version, never half.
• Fingerprint = parser version + analyzer version. A mismatch forces reindexing.
• Identical files share one document and are counted once in statistics; results list all paths.
Incremental indexing
1.  Scan. If the root is missing or unreadable, abort and delete nothing.
2.  Same size, mtime and fingerprint: skip.
3.  Otherwise compute SHA-256. If the hash is already indexed with this fingerprint, just relink the file.
4.  Otherwise parse and upsert, then relink.
5.  Remove vanished files, then documents no file references.
6.  If a modified file fails to parse, record the error and unlink the stale content.
Ranking
For query term t and unit u, with field f:
idf(t)  = ln(1 + (N - df + 0.5) / (df + 0.5))
wtf     = sum over f of  w_f * tf_f / (1 - b_f + b_f * len_f / avglen_f)
score   = sum over t of  idf(t) * wtf / (k1 + wtf)
• This is BM25F. With only body, weight 1, it is BM25 without the constant (k1 + 1) factor, which does not change the order.
• tf is term frequency. idf favours rare terms. b controls length normalization. k1 controls how quickly repeats stop helping.
• Starting values, to be tuned: k1=1.2, b=0.75, weights title 2.5, doc_title 1.5, body 1.0, notes 0.7.
• Skip fields whose average length is 0. Count a unit once in df however many fields match.
• Repeated query terms count once. Ties sort by unit_id.
• Statistics are per collection. Filters are applied to candidates, so filtering never changes a score.
Test fixture (body only): D1 apple banana apple, D2 banana cherry, D3 cherry cherry cherry date. N=3, average length 3.
Query	Unit	Expected score
apple	D1	0.6130
banana	D2	0.2474
banana	D1	0.2136
Query processing and snippets
• Bare terms are OR-combined and ranked. Quoted phrases are required (several phrases are AND-combined) and also contribute to the score through their words.
• A phrase matches when exact-space positions are consecutive within one field.
• A query with no usable tokens returns an empty result, not an error. Limit queries to 500 characters.
• Snippet: re-analyze the stored unit text, pick the window of about 200 characters with the most distinct query terms (phrase hits first), and return plain text plus highlight offsets, never HTML.
API
Base path /api. Errors look like {"error": {"code": "...", "message": "..."}}.
Method and path	Purpose
POST /collections {root}	Register a folder
GET /collections	List collections
POST /collections/{id}/index	Start a job; 202, or 409 if one is running
GET /jobs/{id}	state, total, done, skipped, failed, errors
GET /search?collection_id&q&type&name&limit&offset	Ranked results
GET /documents/{id}	Metadata, paths, unit count
GET /documents/{id}/units/{n}	Page or slide text
GET /documents/{id}/file	Serve the source file
{"total": 1, "took_ms": 0.0, "results": [{
  "document_id": 3, "document_name": "graphs.pptx", "paths": ["..."],
  "file_type": "pptx", "unit_kind": "slide", "unit_number": 12,
  "section": "Dijkstra's algorithm", "score": 4.2,
  "snippet": {"text": "...", "highlights": [[0, 8]]},
  "explanation": [{"term": "dijkstra", "idf": 2.1, "weighted_tf": 1.4, "score": 1.1}]
}]}
The numbers are illustrative. section is the unit title, or empty.
Security: bind to 127.0.0.1, check the Host header, send no permissive CORS headers, serve files only by document ID, and resolve paths to confirm they remain inside the registered root (including symlinks).
UI
One page: folder path input and register button; index button with polled progress and error list; search box; type and name filters; result cards showing name, page or slide, section, highlighted snippet, score and an expandable explanation. PDFs open at file#page=N in viewers that support it. PPTX cannot jump to a slide from a browser, so show the slide text and offer the file. Render all document text with textContent.
Evaluation and benchmarking
• Corpus: files you wrote or that are openly licensed. Do not commit lecture material you have no right to share. Add generated PDF and PPTX fixtures for tests.
• Start with 40 to 50 queries: single terms, multi-word, phrases, technical tokens and a few with no answer. Split into dev (for tuning) and test (reported once tuning is done).
• Labels: query_id, file, unit_number, grade with grades 0, 1, 2. Judge the pooled top 10 of all methods.
• Methods: term-overlap count, TF-IDF cosine, BM25, BM25F. All use the same analyzer.
• Metrics: Precision@5, Recall@10, MRR, NDCG@10. Grades above 0 count as relevant for the first three. Exclude unanswerable queries from averages and report them separately.
• Performance: full and no-change indexing time, p50 and p95 query latency cold and warm, peak memory, index size. Record machine, versions and corpus hash.
• The script generates the report. No hand-typed numbers.
Repository and tests
slidefind/
  models.py
  parsing/{pdf,pptx,registry}.py
  analysis/analyzer.py
  index/{schema.sql,codec,reader,writer}.py
  ranking/{bm25f,baselines}.py
  indexing/{scanner,pipeline,jobs}.py
  search/{query,phrase,snippet,service}.py
  api/{app,routes,schemas}.py
  web/{index.html,app.js,style.css}
benchmarks/{corpus,queries.csv,qrels.csv,run.py}
tests/{unit,integration,fixtures}/
docs/{SPEC.md,decisions/,handoffs/}
Test layers: unit tests per module; hand-computed ranking values; codec round trips; incremental index equals a fresh rebuild (compare by path, page and term, not row IDs); end-to-end folder to API search; hostile inputs (corrupt, encrypted, empty, path escape).
MVP acceptance criteria
• A clean clone installs and passes tests with documented commands.
• A mixed folder indexes; bad files are reported without stopping the job.
• Search returns correct page or slide numbers, snippets and explanations.
• Results survive restart; a second run with no changes parses nothing.
• Modify, rename, delete and duplicate cases give the same results as a fresh rebuild.
• Ranking fixtures match to 4 decimal places.
• One command produces the benchmark report.
Batch plan
Batch	Work	Needs	Parallel with
B0	Foundation and contracts	none	nothing
B1	Parsing	B0	B2, B3, B4
B2	Analyzer	B0	B1, B3, B4
B3	Index storage	B0	B1, B2, B4
B4	Ranking	B0	B1, B2, B3
B5	Indexing pipeline	B1, B2, B3	B6
B6	Query, phrases, snippets	B2, B3, B4	B5
B7	API	B5, B6	B8
B8	Frontend	B0, API section	B7
B9	Benchmark	B5, B6	B7, B8
B10	Integration and release	all	nothing
Your eight tools can take any batch. Use one branch per batch and one agent per branch. A sensible start is your strongest agent on B0, then four others on B1 to B4.
Common preamble (paste before every batch)
You are implementing one batch of SlideFind, a local-first page/slide search engine.
Read docs/SPEC.md fully and docs/handoffs/ before writing code.
Rules:
- Edit only the files your batch lists, plus your tests and handoff note.
- Do not change slidefind/models.py, schema.sql or API shapes. If one is wrong,
  stop and write the proposed change in your handoff.
- Do not use Whoosh, Lucene, Elasticsearch, rank-bm25, SQLite FTS or any
  library that does indexing or ranking.
- No new dependencies without stating why.
- Do not invent performance numbers or claim a command passed unless you ran it.
Finish: run pytest, ruff and mypy; write docs/handoffs/<batch>.md with files
changed, decisions, commands run and their real results, known gaps, next steps.
Batch prompts
B0: Foundation and contracts
Objective: a runnable skeleton with frozen contracts.
Architecture: module table and data flow in SPEC.
Files: pyproject.toml, slidefind/**/__init__.py, models.py, index/schema.sql,
api/schemas.py, README.md, CI workflow, tests/fixtures/make_fixtures.py.
Contracts: copy "Data contracts", schema and API shapes exactly; add ParseError.
Work: package layout; tool config; in-memory fake IndexReader in
tests/fakes.py; script generating small PDF and PPTX fixtures with known text
(use reportlab as a dev-only dependency for PDF).
Edge cases: fixtures include empty page, slide without title, notes, table,
corrupt file, duplicate file.
Tests: imports; schema loads; foreign keys cascade; fake satisfies protocol.
Accept: clean install; pytest, ruff, mypy pass.
Docs: setup commands in README.
Handoff: versions pinned and how to use the fake.
Verify: fresh virtual environment, install, run all checks.
B1: Parsing
Objective: PDF and PPTX to ParsedDocument.
Architecture: parsing knows nothing about analysis or storage.
Files: slidefind/parsing/.
Contracts: Parser, ParsedDocument, ParsedUnit, ParseError.
Algorithm: PDF with pypdfium2, one unit per page, text in body, title field
empty. PPTX with python-pptx: slide order, title placeholder to title, text
frames, grouped shapes (recurse) and tables to body, speaker notes to notes,
doc title to doc_title on every unit.
Edge cases: encrypted, corrupt, zero bytes, wrong extension, image-only page
(keep the unit, add a warning), Office lock files (~$), huge documents.
Tests: exact unit counts, numbers and field text on fixtures; each failure
raises ParseError with a readable reason.
Accept: no parser leaks a library exception; boundaries preserved.
Docs: docs/decisions/parsing.md with limits.
Handoff: parser versions, warning types.
Verify: parse the fixture folder and print a per-file unit summary.
B2: Analyzer
Objective: deterministic technical-text tokenizer.
Architecture: used identically at index and query time.
Files: slidefind/analysis/.
Contracts: Analyzer, Token.
Algorithm: implement "Text analysis" in SPEC, including offset mapping through
normalization, compound positions and protected words. Export a STOPWORDS set;
analyze() never drops them.
Edge cases: ligatures, curly apostrophes, hyphenated line breaks, a*b versus
A*, unbalanced O(, nested O(n log(n)), non-English text, empty string.
Tests: table-driven case for every SPEC row and edge case; offsets slice back
to the source span; same input gives same output.
Accept: all SPEC examples pass.
Docs: docs/decisions/analysis.md.
Handoff: version string and known failures.
Verify: a script prints tokens for the SPEC examples.
B3: Index storage
Objective: persistent positional inverted index.
Architecture: only this module runs SQL.
Files: slidefind/index/ (codec, reader, writer, repository for collections,
files, documents and unit text).
Contracts: IndexReader, IndexWriter, schema.sql. Publish repository method
signatures in the handoff; B5 and B6 use only those.
Algorithm: delta+varint codec; group tokens by (space, term, field); one
transaction per upsert; replace units on reindex; average field length over all
units, counting a missing field as 0.
Edge cases: empty document, very frequent term, more IDs than SQLite's bound
parameter limit (batch them), rollback mid-write, unused terms.
Tests: codec round trips; upsert, replace, delete; persistence after reopen;
rollback leaves old data; no orphan postings. Use a fake Analyzer.
Accept: reader returns correct postings and stats per collection.
Docs: docs/decisions/index.md.
Handoff: repository API.
Verify: write, close, reopen, read back.
B4: Ranking
Objective: BM25F, BM25 and baselines, pure functions over contracts.
Architecture: no SQL, no files.
Files: slidefind/ranking/.
Contracts: Ranker, CorpusStats, Posting, ScoredUnit, TermScore.
Algorithm: "Ranking" in SPEC. BM25 = body-only configuration of BM25F.
Baselines: distinct-term overlap count and TF-IDF cosine (document term weight
1+ln tf, query weight idf=ln(N/df)). TF-IDF needs full unit vector norms: take
them as a constructor argument and document it.
Edge cases: unknown term, N=0, zero average length, ties, b=0 and b=1.
Tests: SPEC fixture to 4 decimals; term contributions sum to score;
monotonicity in tf.
Accept: parameters configurable; deterministic order.
Docs: docs/decisions/ranking.md explaining each parameter with a worked example.
Handoff: constructors.
Verify: run the fixture through the fake reader.
B5: Indexing pipeline
Objective: scan, detect changes, index incrementally, report progress.
Architecture: composes parsers, analyzer and IndexWriter.
Files: slidefind/indexing/.
Contracts: B1 registry, B3 repository; JobStatus fields as in the API table.
Algorithm: the six steps under "Incremental indexing"; one background job at a
time; own SQLite connection in the worker thread.
Edge cases: unavailable root, permission errors, file changing during read
(recheck stat, retry next run), symlink loops and escapes, rename, duplicates,
unsupported types.
Tests: each change type; incremental equals fresh rebuild; second run parses
zero files; one bad file does not stop the job.
Accept: tests pass with real modules.
Docs: indexing behaviour in README.
Handoff: public service interface.
Verify: index fixtures, modify, rerun, compare counts.
B6: Query, phrases and snippets
Objective: SearchService from query string to ranked results.
Architecture: uses IndexReader, Analyzer, Ranker and repository only.
Files: slidefind/search/.
Contracts: result shape in the API section.
Algorithm: "Query processing and snippets". Parse quotes; unmatched quote is
treated as plain text. Phrase check intersects positions shifted by offset.
Apply type and name filters after statistics. Page with limit (1-50) and offset.
Edge cases: only stop words, only punctuation, repeated words in a phrase,
compound tokens in phrases, match only in notes, empty collection.
Tests: phrase adjacency and field boundaries; filters do not change scores;
highlight offsets; stable pagination.
Accept: technical queries from SPEC find the right fixture units.
Docs: query syntax in README.
Handoff: SearchService signature.
Verify: CLI-style script searching the fixtures.
B7: API
Objective: expose indexing and search over HTTP.
Architecture: thin layer, no search logic.
Files: slidefind/api/.
Contracts: api/schemas.py and the API table.
Work: routes, dependency wiring, error mapping, static file serving for web/,
`slidefind serve` entry point.
Edge cases: bad or nonexistent root, duplicate registration, unknown IDs, job
conflict, long query, path traversal, bad Host header, moved source file.
Tests: TestClient for every route and error; end-to-end index then search.
Accept: security rules in SPEC each have a test.
Docs: run instructions; OpenAPI is available.
Handoff: start command and any contract gaps.
Verify: start server, register fixtures, index, search with curl.
B8: Frontend
Objective: the single-page UI.
Architecture: static files calling /api; mock JSON until B7 lands.
Files: slidefind/web/.
Contracts: API section exactly.
Work: "UI" in SPEC; poll job every second and stop when finished; debounce is
not needed, search on submit.
Edge cases: empty results, server down, indexing running, long names, document
text containing HTML, stale responses arriving out of order.
Tests: documented manual checklist; a test that app.js never uses innerHTML.
Accept: full flow works by keyboard against the real API.
Docs: screenshot instructions in README.
Handoff: checklist results, honestly marked if not run in a browser.
Verify: run the checklist after B7 merges.
B9: Benchmark
Objective: reproducible quality and performance report.
Architecture: calls indexing and search services directly.
Files: benchmarks/.
Contracts: label format in "Evaluation and benchmarking".
Work: corpus manifest with hashes and licences; metric functions; pooling tool
that exports unlabelled candidates; runner writing a Markdown report.
Do not assign relevance grades yourself: leave them for the owner.
Edge cases: query with no relevant units, unjudged result (count as 0 and
report how many), ties.
Tests: hand-computed P@K, Recall@K, MRR, NDCG.
Accept: one command reproduces quality numbers exactly on the same corpus.
Docs: benchmarks/README.md with method and limitations.
Handoff: what still needs human labelling.
Verify: run twice and compare quality output.
B10: Integration and release
Objective: prove the MVP criteria and make the repository presentable.
Architecture: whole system; fix defects, add no features.
Files: any, but contract changes need owner approval.
Contracts: all.
Work: walk each acceptance criterion with evidence; review that no forbidden
library is used; README with architecture diagram, quickstart, how ranking
works, honest comparison and real benchmark output; choose a licence with the
owner.
Edge cases: restart during indexing, paths with spaces and Unicode, Windows and
POSIX paths.
Tests: full suite plus clean-clone end-to-end.
Accept: every MVP criterion marked pass, fail or not verified.
Docs: README and docs/decisions/.
Handoff: release checklist and remaining issues.
Verify: fresh clone on a second environment if available.
Later extensions
Add in this order, each measured against the BM25F baseline: TXT and Markdown, proximity boost, prefix suggestions, OCR, then semantic retrieval fused with BM25F. The vector index gets its own interface and stays optional.