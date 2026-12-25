# Release checklist: SlideFind 0.1.0

Checked in batch B10 on 25 December 2026, on branch `batch/B10-release` (from `main` at `94b1c2e`). Status is **Pass**, **Fail** or **Not verified**. "Local" means Windows 11, Python 3.12.10, unless stated. Evidence names tests that ran green or commands whose output was read; nothing is marked Pass from reading code alone unless the row says "by review".

## MVP acceptance criteria (docs/SPEC.md)

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | A clean clone installs and passes tests with documented commands. | Pass | Fresh `git clone` of the B10 branch into an empty folder, new venv, `pip install -e ".[dev]"`, then pytest, ruff, mypy, `benchmarks validate` and a quick benchmark run, with Python 3.12.10 and with Python 3.13.11 (commit `3ba3ce3`): 724 passed and 7 skipped (symbolic links need a privilege this Windows account lacks) on both; ruff and mypy clean; `validate` exit 0; quick benchmark report written. CI does the same from a clean checkout on Ubuntu with 3.11 and 3.12. |
| 2 | A mixed folder indexes; bad files are reported without stopping the job. | Pass | `test_indexing_pipeline.py::test_initial_indexing_of_a_mixed_folder`, `::test_bad_files_do_not_stop_good_files`; browser run: 4 files, `corrupt.pdf` listed with its reason, the other 3 indexed; benchmark: 12 files, 11 indexed, `misc/broken-slides.pptx` reported. |
| 3 | Search returns correct page or slide numbers, snippets and explanations. | Pass | `test_search_after_indexing.py::test_fixtures_indexed_by_b5_answer_the_spec_queries`, `::test_snippets_and_highlights_point_at_the_matched_text`, `::test_ranking_explanations_and_scores_come_from_the_ranker`; `test_api_search.py::test_pdf_page_result`, `::test_pptx_slide_result_from_speaker_notes`; browser run (steps 6–8). |
| 4 | Results survive restart; a second run with no changes parses nothing. | Pass | `test_api_collections_jobs.py::test_index_survives_restart_and_jobs_do_not`, `test_indexing_pipeline.py::test_second_run_parses_nothing_and_reads_nothing`, `::test_runs_are_deterministic_and_survive_reopening`; browser run: identical results and scores after a server restart; re-index after restart skipped all 3 indexed files. |
| 5 | Modify, rename, delete and duplicate cases give the same results as a fresh rebuild. | Pass | `test_indexing_pipeline.py::test_incremental_indexing_equals_a_clean_rebuild` (compares by path, unit and term, not row IDs), `::test_modified_file_is_reindexed_and_old_content_disappears`, `::test_renamed_file_keeps_its_document`, `::test_deleted_file_is_removed`, `::test_duplicates_share_one_document_and_postings`, `::test_deleting_duplicates_keeps_the_document_until_the_last`; browser run step 17 (rename and delete). |
| 6 | Ranking fixtures match to 4 decimal places. | Pass | `test_ranking_bm25f.py::test_spec_fixture_to_four_decimals`, `::test_spec_fixture_full_precision_and_explanation`, and the baseline fixture tests. |
| 7 | One command produces the benchmark report. | Pass | `python -m benchmarks run --out <folder>` wrote `report.md`, `report.json` and CSVs; quality equal to the B9 run (BM25F P@5 0.4682, R@10 0.9311, MRR 0.9432, nDCG@10 0.8685). `test_runner.py::test_a_second_run_gives_identical_quality`. |

## Release areas

| Area | Status | Evidence |
|---|---|---|
| Installation | Pass | Fresh-clone installs above; non-editable install of the built wheel into a new Python 3.12 venv. |
| Package build | Pass | `python -m pip wheel . --no-deps -w dist` builds `slidefind-0.1.0-py3-none-any.whl` (65 entries) containing `slidefind/index/schema.sql`, all 11 web files, metadata with the 6 pinned runtime dependencies and the `slidefind` entry point; no tests or benchmark. |
| Installed package smoke test | Pass | From an unrelated folder with the wheel install: indexing CLI, search CLI, `slidefind serve`; `GET /` 200 HTML, `/app.js`, `/style.css`, `/client.js` 200, `/api/health` `{"status":"ok","version":"0.1.0"}`, search, `/api/openapi.json` 200, foreign Host refused with `invalid_host`. |
| CLI | Pass | `--help`, missing arguments and invalid ports exit 2; missing folder exits 2 and creates no database; missing, foreign or non-SQLite databases give one-line errors with exit 2 (fixed in B10); port in use gives Uvicorn's one-line error and exit 3; Ctrl+C is handled by Uvicorn. `tests/integration/test_cli.py`, `tests/unit/test_api_app.py`. |
| Windows and POSIX paths, spaces, Unicode | Pass (Windows); POSIX by CI | Local: folder `lib 講義` under `b10 e2e ü`, database `index ü.db`, file renamed to `renamed slides ü.pptx`, CLI test folder `Lecture notes ü 2026/講義 ノート/グラフ.pdf`. The same tests run on Ubuntu in CI. macOS: Not verified. |
| API | Pass | 19 API search tests, 19 security tests and 14 collection and job tests in `tests/integration/test_api_*.py`; curl smoke test of the installed wheel. |
| Frontend | Pass | `tests/integration/test_web_ui.py` (UI test pages in headless Chrome); B10 browser run of 17 steps in real headless Chrome 159 (below). |
| PDF parsing | Pass | `tests/unit/test_parsing_pdf.py` (encrypted, corrupt, truncated, zero pages, wrong extension, blank and image-only pages, page and size limits, Unicode paths), `test_parsing_general.py` (no library exception leaks). |
| PPTX parsing | Pass | `tests/unit/test_parsing_pptx.py` (titles, groups, tables, notes, empty slides, corrupt, encrypted or legacy files, size limits, Unicode paths), `test_parsing_general.py` (Office lock files skipped). |
| Incremental indexing | Pass | `tests/integration/test_indexing_pipeline.py` (34 test functions: every change type, fingerprints, failures, unavailable roots). |
| Restart during indexing | Pass | `test_indexing_pipeline.py::test_interrupted_run_recovers_to_a_clean_rebuild`, `test_index_crash.py::test_killed_writer_leaves_previous_version`; B10 manual run: `slidefind serve` killed (TerminateProcess) at 60 of 400 PDFs; after restart, search worked on the 480 committed units, the next job skipped those 60 files and finished, and 5 queries returned the same top 50 (documents, unit numbers, scores) as a clean rebuild by the indexing CLI. `PRAGMA integrity_check` ok, `foreign_key_check` empty, journal mode WAL. |
| Database integrity | Pass | `test_index_store.py` (frozen schema, foreign keys and WAL on every connection, reopen, foreign and corrupt files, transactions, snapshot isolation), `test_index_writer_reader.py`, `test_index_crash.py`. |
| Search and ranking | Pass | `tests/unit/test_search_*.py`, `tests/unit/test_ranking_*.py`, `tests/integration/test_search_*.py`, `test_ranking_with_index.py`. |
| Persistence | Pass | Criterion 4. |
| Offline operation | Pass by review; not run with networking disabled | No HTTP client or socket code in `slidefind/` or `benchmarks/`; the web files reference no other host; the browser run talked only to `127.0.0.1`. Swagger UI at `/api/docs` needs internet (documented). |
| Benchmark | Pass | Criterion 7; `benchmarks validate` reports 12 files, 36 units, 49 queries, 161 judgments; quick runs in the fresh clones. |
| Judgments review | Pass (document); owner review pending | `benchmarks/JUDGMENTS_REVIEW.md`, generated from the CSVs and kept in sync by `tests/benchmark/test_review.py`. The judgments have not been independently validated. |
| Python 3.11 CI | Pass | PR #12 at `5de785d`, Ubuntu, Python 3.11.18: 730 passed, 1 skipped; ruff, mypy, `benchmarks validate` and the quick benchmark passed (BM25F nDCG@10 0.8685); report artifact uploaded. Not installed locally. |
| Python 3.12 CI | Pass | PR #12 at `5de785d`, Ubuntu, Python 3.12.16: the same results as 3.11. |
| Security review | Pass | `docs/decisions/release.md` ("Security model"), `tests/integration/test_api_security.py`. |
| Forbidden libraries | Pass | Repository search for Whoosh, Lucene, Elasticsearch, rank-bm25, FTS3/4/5 and similar finds documentation mentions only; dependency list reviewed. |
| Documentation | Pass | README rewritten; `docs/decisions/release.md`; this checklist; `docs/handoffs/B10.md`. Mermaid diagrams not render-checked locally. |
| Limitations documented | Pass | README "Limitations"; `benchmarks/README.md` "Limitations". |
| Licence | **Not verified: needs the owner** | No licence chosen; see README "Licence". |
| PyPI or GitHub release | Not done (by decision) | Needs the owner's approval. |

## Browser run (B10)

Real headless Chrome 159 driven through the DevTools protocol, against `slidefind serve` with a fresh database in a folder with spaces and non-ASCII characters. All 17 steps passed, with no console errors:

1. UI served and connected; `/api/health` returns version 0.1.0.
2. The first Tab focuses "Skip to search".
3. Folder registered by keyboard; indexing completed with 1 problem (`corrupt.pdf`, reason shown).
4. Job API: 4 total, 4 done, 1 failed.
5. Collection root stored as the resolved long path with its Unicode name.
6. `dijkstra`: PPTX slide 1 and PDF page 1, matching the API's results.
7. `"priority queue" dijkstra`: one slide, phrase highlighted.
8. Explanation table: `prioriti` 0.1832, `queue` 0.1832, `dijkstra` 0.2530, total 0.6194.
9. Type filter PPTX: only the slide.
10. Name filter `sample.pdf`: the duplicate PDF, with "Identical copy at: sample.pdf".
11. "Open PDF" link `/api/documents/1/file#page=1` returns 200 `application/pdf`.
12. PPTX "Show slide text" shows the slide and notes; the PPTX is offered as a download.
13. `"search graph"`: "No matches" with the phrase hint.
14. Server stopped: "Server offline" banner.
15. Server restarted on the same database: collection kept, identical results and scores; the old job ID returns 404.
16. Re-index after restart: 3 unchanged files skipped, the failed file reported as unchanged since it failed.
17. After renaming the PPTX to `renamed slides ü.pptx` and deleting the duplicate PDF: the new name is found, the duplicate note is gone.

## Remaining issues

- Licence choice (owner).
- Owner review of the relevance judgments (`benchmarks/JUDGMENTS_REVIEW.md`).
- Python 3.11 is verified on CI only; macOS is not verified.
- Offline operation is verified by review, not with networking disabled.
- Benchmark: the query `the` returns 32 results (stop-word-only queries search for stop words); `"shortest path"` and `"graph search"` score 0 because phrases are exact. These are documented behaviour, not regressions.
