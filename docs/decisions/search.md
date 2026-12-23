# Search decisions (B6)

Status: implemented in `slidefind/search/`. B0 contracts, `schema.sql` and B2–B5 are unchanged. B6 does not import B5; it reads the index only through `IndexReader` and `Repository`, which B5 fills.

## Boundaries

```text
slidefind/search/
  query.py     parse_query: quotes, phrases, bare terms, stop words, scoring terms
  phrase.py    term_offsets, phrase_starts, matching_units: positional phrase matching
  snippet.py   find_hits, make_snippet, build_snippet: windows and highlight offsets
  service.py   SearchService: retrieval, phrase filter, ranking, filters, pagination
  __main__.py  python -m slidefind.search <db> <collection_id> <query> [...]
```

- **Text:** tokenized only by the analyzer that is passed in. There is no second normalizer, stemmer or tokenizer.
- **Postings and statistics:** read only through the `IndexReader` protocol. Units, documents, paths and text come from B3's `Repository`.
- **Scores:** come only from the `Ranker` that is passed in, `BM25F()` by default.
- **No SQL:** the package has no SQL and does not import `sqlite3`.

## Query grammar

```text
query   := part*
part    := phrase | bare-text
phrase  := QUOTE text QUOTE        QUOTE is ", U+201C or U+201D
```

- **Pairing:** quotes pair up left to right. A last unmatched quote is dropped and the text after it is bare: `graph "search` is the bare terms `graph search`. Empty phrases (`""`) and phrases with no tokens (`"!!!"`) are ignored.
- **Bare terms** are OR-combined and ranked. Duplicates by stem count once.
- **Phrases** are required. Several phrases are AND-combined.
- **Stop words:** dropped from bare terms unless nothing else remains in the query (SPEC). `the graph` searches `graph`, while `the` alone searches `the`. With a phrase present, bare stop words are dropped. Phrases keep their stop words, so `"to be or not to be"` works.
- **Scoring terms** are the stems of the kept bare terms plus the stems of every phrase word, distinct, in query order. That is how phrases "contribute to the score through their words".
- **Length:** over 500 characters raises `QueryTooLongError`, a `ValueError`. Exactly 500 is allowed.
- **Empty queries:** a query with no usable tokens (empty, whitespace, punctuation) returns an empty page, not an error. Nothing is read from the index.

`ParsedQuery` is returned with every page: phrases, bare terms (exact, stem and the query text they came from), dropped stop words, scoring terms and highlight terms. It explains what was searched.

## Exact and stem spaces (the B4 finding)

B4 integration showed that the stem space holds **stemmed** terms. The analyzer stores `apple` as `appl` and `cherry` as `cherri`, so looking up a raw query word in the stem space finds nothing. B6 never sends query text to the index. Every lookup uses an analyzer `Token`:

| Lookup | Space | Term sent to `IndexReader.postings` |
|---|---|---|
| Bare terms, and phrase words for scoring | `"stem"` | `token.stem` (`Apples` → `appl`) |
| Phrase matching | `"exact"` | `token.exact` (`Apples` → `apples`) |

A test wraps the real SQLite reader and records every `postings` call. For the query `Apples cherry`, the calls are exactly `("appl", "stem")` and `("cherri", "stem")`. The raw word is never sent. A second test confirms phrase lookups go to the exact space.

Consequences:

- `apples pie` (bare) matches "apple pie", but `"apples pie"` (phrase) does not. Phrases match the exact form, as the SPEC requires.
- Terms the stemmer leaves alone (`graph`, `x_i`, `3.14`, `C++`) have the same string in both spaces and are found either way.

## Candidate retrieval

For each search, inside one read snapshot (`IndexStore.snapshot`, wired by `SearchService.from_store`):

1. Stem-space postings for each scoring term: one `postings` call per distinct term.
2. For each phrase, exact-space postings for each distinct phrase term, then `matching_units`. Candidates are the intersection over all phrases. If it is empty, the search stops.
3. Without phrases, candidates are every unit with a posting for any scoring term (OR).
4. `stats(collection_id)`, and `field_lengths` for the units in the stem postings.

Only the postings of the query's own terms are loaded; no unit is scanned without a posting.

## Phrase matching

A phrase becomes `(term, offset)` pairs from its analyzer tokens: `term_offsets`, where offset is the token position minus the first position. It occurs in a field at start `p` when every pair has a position `p + offset` in that field. `phrase_starts` intersects the positions of each term shifted back by its offset, starting from the rarest term.

- **Same unit and same field.** Positions are grouped by (unit, field), so a phrase never spans two fields. "machine" in the title and "learning" in the body do not match `"machine learning"`; a test covers this.
- **Order and adjacency.** Positions must be consecutive and in order, so `"search graph"` does not match "graph search".
- **Repeated words.** These work unchanged: `"the the"` is `[("the", 0), ("the", 1)]`.
- **Compounds.** These keep the analyzer's positions: `"tcp/ip stack"` requires `tcp/ip` and `tcp` at p, `ip` at p+1 and `stack` at p+2. It matches text that says "TCP/IP stack" but not "TCP IP stack". `"IP stack"` matches both, because compound parts take ordinary positions.
- **Space.** The functions take a `space` argument, so the same code can match on stems. The search uses the exact space, per the SPEC.
- **Where it matched.** `matching_units` returns the fields each unit matched in.

## Ranking integration

- The ranker receives **all** stem postings of the scoring terms and the lengths of all units in them, so df and N are the whole collection's. The phrase filter and the type and name filters are applied **after** ranking. Neither changes a score, and a test compares scores with and without filters.
- Scores, `TermScore` explanations and ordering (score descending, then `unit_id`) are the ranker's, unchanged. B6 adds no formula, constant or weight.
- With phrases, the ranked list is cut down to the phrase candidates. Every phrase word is a scoring term, so a phrase match always has a score. A defensive fallback adds any candidate the ranker left out with score 0.
- Repeated query terms are already distinct before ranking; a test checks scores do not change.
- **Tested values:** the expected scores in the tests are hand calculations of the SPEC formula. For example, `graph search` over three one-page documents of lengths 3, 2 and 5 gives 0.28603555538874803, 0.2277490648567012 and 0.0725714090350666.

## Filters and pagination

- **`file_type`:** `"pdf"` or `"pptx"`. Anything else raises `ValueError`.
- **`name`:** case-insensitive substring of any linked path (relative, `/` separated), so it matches file names and folder names.
- **`limit`:** 1–50, default 10. **`offset`:** ≥ 0. Out of range raises `ValueError`.
- **`total`:** the number of matching units after filters, before pagination.
- **Order:** the ranker's order is deterministic, so pages concatenate to the full list. A test checks this.
- **Unknown collection:** raises B3's `NotFoundError`.

## Results

`SearchResult` has the API result fields (`document_id`, `document_name`, `paths`, `file_type`, `unit_kind`, `unit_number`, `section`, `score`, `snippet`, `explanation`) plus `unit_id` and `document_title`.

It is a search-layer dataclass, not the API's Pydantic model. The search layer must not depend on the HTTP layer, and the API model forbids the two extra fields. `to_api_dict(page)` returns exactly the API's `SearchResponse` shape; a test validates it with `SearchResponse.model_validate`.

- **`document_name`:** the file name of the first linked path in sorted order. Identical files share one document, and `paths` lists all of them.
- **`section`:** the unit's `title` field, or `""` (SPEC).
- **`explanation`:** the ranker's `TermScore` tuple.

## Snippets and highlights

**Algorithm** (SPEC: re-analyze the stored text, about 200 characters, most distinct query terms, phrase hits first):

1. For each of `body`, `notes` and `title`, re-analyze the stored text and collect hits:
   - single-term hits: tokens whose `stem` is a highlight term
   - phrase hits: the span from the first to the last token of each phrase occurrence, found with the same `phrase_starts` on the field's exact tokens

   `doc_title` is skipped because it is the same on every unit.
2. Score every window that starts at a hit and holds the hits ending within 200 characters by (distinct phrases, distinct terms). This is a two-pointer pass, linear in the number of hits. The earliest best window wins.
3. Pick the field with the best window. Ties go to body, then notes, then title. With no hit anywhere, use the start of the first non-empty field without highlights.
4. Centre the window on the chosen hits, keep it inside the text, and move its edges inward to word boundaries without cutting a chosen hit. Edge whitespace is trimmed.
5. Prefix `… ` when the snippet does not start at the beginning of the field, and suffix ` …` when it does not reach the end.

**Text:**
- Snippets are plain text cut from the stored field text. The only changes are the optional ellipses, and line breaks and tabs replaced by spaces one character for one, so offsets do not move.
- No HTML is added, and stored text such as `<script>` is returned as is. The frontend must render it with `textContent` (SPEC).

**Highlights:**
- Ranges are `(start, end)`, half-open, relative to `Snippet.text`, in Python string indices (Unicode code points).
- They are sorted, overlapping or touching ranges are merged (a compound `TCP/IP` and its parts become one range), and only hits fully inside the window are included.
- Every range satisfies `0 <= start < end <= len(text)`, checked over many shapes in the tests.
- Stop words are highlighted only as part of a phrase, or when the query has nothing but stop words.

**Note for B8:** JavaScript strings index by UTF-16 code units. For text with characters outside the Basic Multilingual Plane (emoji, rare CJK), convert offsets with `Array.from(text)` before slicing.

## Known limitations

- **Phrases need the exact inflection.** `"apples pie"` does not match "apple pie". This follows the SPEC; bare terms are stemmed.
- **Compound phrases need the compound.** A phrase containing a compound (`"TCP/IP stack"`) needs the compound in the text; "TCP IP stack" does not match.
- **Cost grows with term frequency.** Ranking loads all postings and lengths of the scoring terms, not just the candidates, to keep document frequencies exact. A very common term (a stop word, when it is the whole query) costs a pass over its postings.
- **Snippets come from one field.** A unit whose matches are split across body and notes shows the better of the two.
- **Code-point offsets.** Highlight offsets are code points (see the B8 note above).
- **`document_name` is the first path by sort order,** not necessarily the "original" of a set of duplicates.
- **No prefix, fuzzy or proximity matching,** and no boolean operators beyond the SPEC grammar.
