# SlideFind benchmark

This folder holds a reproducible evaluation of SlideFind. It measures three things:

1. **Search quality:** does SlideFind return the relevant pages and slides, and rank them first?
2. **Performance:** how long indexing and queries take, and how that changes as the corpus grows.
3. **Reproducibility:** the corpus, queries, judgments and settings are files in the repository, and every report records the corpus hash and environment. Two runs can be compared mechanically.

The benchmark runs SlideFind itself: the B1 parsers, B2 analyzer, B5 indexer and B3 index build a temporary database, and every query goes through B6's `SearchService`, as the API does. Nothing is mocked, and no ranking or parsing logic is reimplemented here. It needs no network, service or account.

## Running it

From the repository root, with the `dev` extra installed (`python -m pip install ".[dev]"`; ReportLab is needed to write PDFs):

```powershell
.\.venv\Scripts\python -m benchmarks run                       # full run, about a minute
.\.venv\Scripts\python -m benchmarks run --quick --out out\q   # seconds: 1 run, no scaling
.\.venv\Scripts\python -m benchmarks validate                  # check the dataset only
.\.venv\Scripts\python -m benchmarks compare out\a out\b       # compare two runs
```

On macOS or Linux use `.venv/bin/python`.

**`run` options** override `benchmark.toml`:

| Option | Meaning |
|---|---|
| `--out DIR` | output folder. Default: `benchmarks/results/<UTC time>/`, which Git ignores. |
| `--quick` | 1 measured index run, no warm-up, 1 warm query pass, no scaling, no memory run |
| `--iterations N`, `--warmup N` | measured and untimed index runs |
| `--warm-passes N` | timed passes over all queries after the cold pass |
| `--scale 0,40,160` | synthetic documents added for each scaling step (empty for none) |
| `--methods bm25f,bm25,tfidf,overlap` | ranking methods to evaluate (`bm25f` is required) |
| `--no-memory` | skip the `tracemalloc` indexing run |
| `--config FILE` | another dataset |

**Exit codes:**

- **0:** success.
- **1:** the run finished but something is wrong: a query failed, the index does not match the manifest, or `compare` found a quality difference.
- **2:** invalid arguments or an invalid dataset. Every problem is listed.

**Safety:**

- The run works in a new temporary folder, removed afterwards even on errors.
- It only reads the corpus folder, and it never opens an existing SlideFind database or collection.

## Files

```text
benchmarks/
  benchmark.toml        configuration: dataset paths, judgment mode, cut-offs, run settings
  queries.csv           49 queries with their information needs
  qrels.csv             relevance judgments (SPEC label format)
  corpus/manifest.json  every corpus file with SHA-256, type, units, expected outcome, licence
  corpus/files/         the corpus (committed; binary in .gitattributes)
  corpus_source.py      the text of the corpus; make-corpus turns it into corpus/files
  cli.py                python -m benchmarks ...
  dataset.py            loading and validation
  metrics.py            P@K, R@K, RR, nDCG@K, macro averages
  methods.py            the four B4 rankers, passed to B6's SearchService
  evaluate.py           runs the queries and scores them
  perf.py               clock, percentiles, summaries
  runner.py             the run: index, check, evaluate, measure
  report.py             JSON, CSV and Markdown writers
  compare.py            comparing two reports
  pool.py               exporting unlabelled candidates for judging
  corpus.py, docgen.py  writing corpus and synthetic documents
  env.py                environment and Git details
```

## The dataset

### Corpus

There are 12 files: 5 PDF and 7 PPTX. One PPTX is deliberately broken, so 11 documents give 36 units: 15 PDF pages and 21 slides.

- **Authorship:** all text was written for this project (`corpus_source.py`) and is released under CC0-1.0. It contains no third-party or private material.
- **Topics:** heaps and priority queues, graph algorithms, sorting, HTTP, REST APIs, C++ templates and the STL, C++ memory management, database indexes, SQL, a meeting note, and an overview of search engines.
- **Fields:** the PPTX slides use titles, body text and speaker notes; every unit also carries its document title.
- **Deliberate traps:**
  - words with a second sense: *heap* memory versus the heap data structure, a *queue* of support tickets, *topological sorting*
  - near-miss phrases: the corpus says "shortest paths", and the phrase "graph search" appears only in a note saying the deck is *not* about it
  - text about phrase queries that quotes `"shortest path"`
- **Technical tokens:** `C++`, `C#`, `TCP/IP`, `HTTP/1.1`, `O(n log n)`, `B-tree`, `404`, `BM25F`, `/v2/orders`.

**Generating the files:** `python -m benchmarks make-corpus` rebuilds `corpus/files` and the manifest from `corpus_source.py`.

- PDFs come out byte-identical, because ReportLab writes them in invariant mode.
- PPTX files have new timestamps inside the ZIP, so their hashes change while their text stays the same.
- That is why the files are committed and the run refuses a corpus whose hashes differ from the manifest.

**Unit identifiers** are `<path relative to corpus/files>#<page or slide number>`, for example `algorithms/graph-algorithms.pptx#4`. They never depend on machine paths or database ids.

### Queries

`queries.csv` has 49 queries. The columns are:

| Column | Meaning |
|---|---|
| `query_id` | stable id |
| `split` | `dev` or `test` (SPEC: tune on dev, report test) |
| `text` | sent to SlideFind exactly as written, quotes included |
| `need` | the information need the judgments were written against |
| `answerable` | `no` for the 5 queries with nothing relevant |
| `features` | `;`-separated tags (below) |
| `type` | the search's type filter (`pdf`, `pptx` or empty) |

SlideFind has no per-query search-space switch: bare words always match in the **stem space** and quoted phrases in the **exact space** (B6). So the exact-versus-stem cases are pairs of queries:

- `heap` / `heaps`, `graph` / `graphs` and `templates` / `template`: bare words, with the same judgments, so stemming should make them equal.
- `"shortest paths"` / `"shortest path"`: the plural is the corpus's own wording, while the singular is exact space with a different inflection.
- `"priority queue"` / `"queue priority"` and `"graph search"` / `"search graph"`: word order.

**Feature tags:**

| Tag | Meaning |
|---|---|
| `term` | one bare word |
| `multi_term` | several bare words, OR-combined |
| `phrase` | a quoted phrase |
| `phrase_order` | the words of a phrase in an order the corpus never uses |
| `stem` | an inflected form that should match by stem |
| `exact_inflection` | a phrase whose inflection differs from the text |
| `technical` | technical tokens such as `C++` or `TCP/IP` |
| `ambiguous` | a word with an unrelated second sense in the corpus |
| `title` | the answer is in a slide title |
| `doc_title` | the words occur in document titles |
| `notes` | the answer is (or is also) in speaker notes |
| `body` | the answer is in body text |
| `no_answer` | nothing in the corpus is relevant |
| `stop_words` | only stop words |
| `filter` | uses the type filter |
| `vocabulary_mismatch` | the relevant units say it in other words |

### Relevance judgments

`qrels.csv` uses the SPEC label format: `query_id,file,unit_number,grade`.

**Grades:**

| Grade | Meaning |
|---|---|
| **2** (highly relevant) | the unit is mainly about the information need and answers it directly |
| **1** (partly relevant) | the unit gives real information about the need but is mainly about something else |
| **0** (not relevant) | the topic is absent, only mentioned in passing, or the words match in another sense |

**How they were written:**

- The judgments were written by hand from the corpus text and each query's written `need`, after writing the corpus and **before any search was run**. They were not derived from, or adjusted to, SlideFind's output.
- Several judgments deliberately disagree with what a keyword engine can do. Queries `q10` and `q13` have relevant units that do not contain the query phrase. They measure the cost of exact phrase matching honestly.
- Rows with grade 0 are written out for the deliberate traps (for example `q01` and the heap-memory slides), to document the decision.

**Completeness:** `benchmark.toml` sets `judgments = "complete"`.

- With 36 units, each query's need was checked against every unit, so a unit without a row is **not relevant**.
- The report still counts such retrieved units ("without a judgment row").
- With `judgments = "pooled"`, those units are *unjudged*. They are still counted as not relevant (SPEC), and the count tells you how much the score may be underestimated.

**Assessors:** one assessor, the author of this batch, as the B9 instructions asked. The SPEC suggests the owner assigns grades; the owner should review `qrels.csv` before using the numbers for decisions (see "Limitations").

**Validation:** `validate` and every `run` reject the dataset when:

- columns are missing, or the CSV is malformed
- a query id is unknown or duplicated, or a split, feature or type is unknown
- a grade is not 0, 1 or 2
- a file or unit is not in the manifest
- an answerable query has no relevant unit, or an unanswerable query has one
- a filtered query judges a unit of the other type relevant
- a corpus file is missing, extra, or has a different SHA-256

## Metrics

rel_i is the grade at rank i, and R is the number of units judged relevant (grade > 0). "Relevant" means grade > 0.

| Metric | Definition |
|---|---|
| Precision@K | \|{i ≤ K : rel_i > 0}\| / K |
| Recall@K | \|{i ≤ K : rel_i > 0}\| / R. Undefined when R = 0 |
| Reciprocal rank | 1 / (rank of the first relevant result within the top `depth`), or 0 if there is none. MRR is its mean |
| DCG@K | Σ_{i=1..min(K,n)} (2^rel_i − 1) / log2(i + 1) |
| nDCG@K | DCG@K / IDCG@K, where IDCG@K is the DCG@K of the judged grades sorted high to low. Undefined when R = 0 |

- **Cut-offs:** K is 5 for precision and 10 for recall and nDCG (SPEC). The ranking is cut at `depth` = the largest K, so RR looks no deeper than the other metrics.
- **Precision divides by K** even when fewer than K results come back. So a query with only one relevant unit scores at most 0.2 on P@5, which explains the low P@5 of single-answer queries.
- **Gains** are exponential (0, 1, 3 for grades 0, 1, 2) and the discount is logarithmic.
- **Undefined values** are `null` in JSON and empty in CSV, never NaN.
- **Input errors:** metric functions raise `ValueError` for an invalid K, an invalid grade, or more relevant results than judged relevant units (for example duplicates). SlideFind returns each unit at most once.
- **Aggregation:** macro-averages over the answerable queries, so every query weighs the same. Reported for all queries, per split and per feature.
- **Unanswerable queries** are excluded from the averages, as the SPEC requires. They are reported separately: how many returned nothing, and the result counts of the others.
- **Failed queries:** a query that raises an error scores 0 on every metric and *stays* in the averages. It is listed under warnings, and the run exits 1.
- **Ties** in score are kept in SlideFind's order (by unit id). The report lists queries where the result at the cut-off ties with the next one.

The metrics are pure functions in `metrics.py`, tested against hand-computed values in `tests/benchmark/test_metrics.py`.

**Methods compared** (all through the same `SearchService`, so query parsing, phrase filtering, the analyzer and snippets are identical):

| Method | What it is |
|---|---|
| `bm25f` | BM25F with the default field weights: what SlideFind ships |
| `bm25` | BM25 over the body only |
| `tfidf` | TF-IDF cosine. The unit norms are computed by analysing each unit's stored text with the same analyzer |
| `overlap` | the number of distinct query terms present |

No parameter was tuned. The benchmark does not change the analyzer, the rankers, BM25F's parameters or the schema.

## Performance measurements

All timings use `time.perf_counter_ns`, which is monotonic and high-resolution. Setup is never inside a timed region: copying files, generating synthetic documents, opening the database and registering the folder all happen before timing starts.

| Measurement | How |
|---|---|
| Full index | `Indexer.run` on a new database: `warmup` untimed runs, then `iterations` timed runs. Median, min, max, mean and standard deviation are reported |
| No-change re-index | a second `Indexer.run` right after each full run. Every file is unchanged, so nothing is parsed |
| Files and units | from the indexer's report and the index statistics. Throughput is units (or files) per second over the median full run |
| Index size | the SQLite file and its WAL sidecars after the store is closed |
| Peak memory | one extra full index under `tracemalloc`, kept out of the timed runs. It counts Python allocations only, not SQLite or PDFium native memory |
| Query latency | `SearchService.search` with BM25F, including snippets. The **cold** pass is each query once on a newly opened connection; then `warm_passes` timed passes. Per query: cold time and warm median. Overall: median and p95 (nearest rank, shown only with at least 20 samples) |
| Scaling | for each `scale` value N: the corpus plus N synthetic documents, then full and no-change indexing, and warm query latency. Quality is not computed on these corpora |

**Synthetic documents** alternate PDF and PPTX, 3 units each. Their text comes from `random.Random(f"{seed}:{i}")` over a fixed vocabulary that includes the evaluation topics, so posting lists really grow. Every document is different; none is a copy (a copy would just be linked, not indexed). The text is filler with an artificial word distribution, so scaling numbers show trends, not real-corpus speed.

Timings are measurements, not pass/fail thresholds. The tests check that they exist and have the stated number of samples, never how fast they are.

## Reports

`run` writes five files to the output folder:

| File | Contents |
|---|---|
| `report.json` | everything (`schema_version`, `environment`, `config`, `dataset`, `indexing_check`, `quality`, `performance`, `warnings`, `limitations`). Per query and method: the top results with unit id, grade, whether a judgment row exists, and score; the metrics; first relevant rank; unjudged count; ties; error |
| `query_metrics.csv` | one row per method and query: configuration, total matches, the four metrics, first relevant rank, `retrieved` (unit ids joined with `\|`), `grades`, error |
| `query_latency.csv` | one row per query: cold ms, warm median ms, warm samples, error |
| `performance.csv` | one row per measurement: `section,measurement,value,unit,samples` |
| `report.md` | the human-readable report: overview and environment, dataset, method, aggregates by method and split, results by feature, unanswerable queries, per-query table, weakest queries, performance, scaling, warnings, limitations |

Every number in them comes from the run.

**Illustrative structure only** (not real values):

```json
{"quality": {"primary_method": "bm25f", "methods": {"bm25f": {
  "summary": {"overall": {"queries": 44, "failed": 0, "metrics": {"precision@5": "…", "ndcg@10": "…"}}},
  "queries": [{"query_id": "q07", "metrics": {"…": "…"},
               "results": [{"rank": 1, "unit": "algorithms/graph-algorithms.pptx#4", "grade": 2, "judged": true, "score": "…"}]}]}}}}
```

**Reading the numbers:** start with nDCG@10 and recall@10 per feature, then read the weakest queries. Low P@5 on single-answer queries is expected (see above). A phrase query with recall 0 usually means the relevant units word it differently.

## Comparing runs

```powershell
.\.venv\Scripts\python -m benchmarks compare benchmarks\results\A benchmarks\results\B
```

- **Quality** (corpus hash, cut-offs, indexing check, every ranking, grade and metric) must be identical on the same corpus, dataset and SlideFind version. Any difference is listed and the exit code is 1.
- **Timings** are printed side by side as ratios and are never treated as differences.
- To compare code versions, run the benchmark on each commit on the same machine; each report records the commit and whether the tree had uncommitted changes.

## Extending the dataset

**Add a query:**

1. Append a row to `queries.csv` with a new id, a split, the text and the written need.
2. Set `answerable` and `features`.
3. Add `qrels.csv` rows for every unit with grade 1 or 2, and 0 rows for traps worth documenting. Judge from the need and the text, not from search results.
4. Run `python -m benchmarks validate`.

**Add a document:**

1. Add a `PdfDoc` or `PptxDoc` to `corpus_source.py`.
2. Run `python -m benchmarks make-corpus`, which rewrites the files and manifest.
3. Judge the new units for **every** existing query, to keep the judgments complete.
4. Run `validate` and commit the files, the manifest and the judgments together.

**Evaluate your own folder:**

1. Run `python -m benchmarks pool --corpus <folder> --queries <queries.csv> --out candidates.csv`. It writes the union of each method's top 10 per query, with an empty grade column and the methods that found each unit.
2. Fill in the grades by hand.
3. Write a `benchmark.toml` with `judgments = "pooled"` and a manifest for that folder.

## Limitations and sources of bias

- **Small corpus:** 36 units, all synthetic, all written by one person. Absolute scores say little about real lecture material; per-feature results and method comparisons are more informative.
- **Single assessor:** one person wrote both the corpus and the judgments, with no inter-assessor agreement, and the owner has not reviewed them yet. Writing text and judgments together can make queries easier than real ones.
- **No tuning:** BM25F parameters were not tuned, so the dev/test split is only reported, not used.
- **Unanswerable queries:** they are excluded from averages (SPEC) and reported beside them.
- **Cold latency is not fully cold:** the operating system's file cache and Python's stemmer cache may already be warm from indexing, and the benchmark does not flush them.
- **Machine-dependent timings:** they vary with load. Compare runs from one machine, and read medians rather than single values.
- **Synthetic scaling corpora:** their word statistics differ from real text.
- **Memory:** only Python allocations are measured.
- **Not a comparison with other search engines:** the benchmark makes no claim about tools such as Recoll or SQLite FTS5.
