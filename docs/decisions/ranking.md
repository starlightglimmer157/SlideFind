# Ranking decisions (B4)

Status: implemented in `slidefind/ranking/`. The frozen contracts in `slidefind/models.py` (`Ranker`, `CorpusStats`, `Posting`, `TermScore`, `ScoredUnit`, `IndexReader`) are unchanged.

## Boundaries

Rankers are pure functions of `Ranker.rank(stats, postings, lengths)`. They run no SQL, read no files and know nothing about SQLite. A test parses every module in the package and fails if any of them imports `sqlite3`, `os`, `pathlib`, `io`, the index, parsing or analysis packages, or calls `open`.

```text
slidefind/ranking/
  bm25f.py      BM25F, BM25, bm25_idf, default constants
  baselines.py  TermOverlap, TfIdfCosine, unit_vector_norm
  common.py     term_frequencies, finish (ordering), rank_terms (IndexReader glue)
```

`common.py` is not in the SPEC file list. It holds the grouping and ordering code shared by all four rankers, and the optional `rank_terms` helper.

## BM25F

From the SPEC, for query term t, unit u and field f:

```text
idf(t)  = ln(1 + (N - df + 0.5) / (df + 0.5))
wtf     = sum over f of  w_f * tf_f / (1 - b_f + b_f * len_f / avglen_f)
score   = sum over t of  idf(t) * wtf / (k1 + wtf)
```

- **N** is `CorpusStats.unit_count`.
- **df** is the number of distinct units with at least one posting for t in a scored field. A unit that matches in title, body and notes counts once.
- **tf_f** is `len(posting.positions)` for that unit and field.
- **len_f** is `lengths[unit_id][field]`. **avglen_f** is `CorpusStats.avg_field_len[field]`.
- The result is ordered by score descending, then `unit_id` ascending.

### Constants

| Name | Value |
|---|---|
| `DEFAULT_K1` | 1.2 |
| `DEFAULT_B` | 0.75 (every field) |
| `DEFAULT_FIELD_WEIGHTS` | title 2.5, doc_title 1.5, body 1.0, notes 0.7 |

All of these are constructor parameters. The SPEC calls them starting values to be tuned.

### BM25

`BM25(k1, b)` is `BM25F` with `field_weights={"body": 1.0}`. With one field of weight 1 the formula is BM25 without the constant `(k1 + 1)` factor, which does not change the order. Because unlisted fields are ignored completely, BM25's df counts only units with the term in the body.

## Parameters, with worked examples

Every number here uses the SPEC fixture unless stated: D1 `apple banana apple` (length 3), D2 `banana cherry` (2), D3 `cherry cherry cherry date` (4). Body only, N = 3, average body length 3.

### N and df: idf

idf rewards rare terms. `apple` occurs in one unit and `banana` in two:

```text
idf(apple)  = ln(1 + (3 - 1 + 0.5) / (1 + 0.5)) = ln(2.667) = 0.9808
idf(banana) = ln(1 + (3 - 2 + 0.5) / (2 + 0.5)) = ln(1.6)   = 0.4700
```

The `+ 1` inside the logarithm keeps idf positive even when a term is in every unit. A term can therefore never lower a score. If the statistics claim fewer units than the postings contain (df > N, impossible in a consistent index), N is raised to df so the logarithm stays defined.

### tf and k1: saturation

`wtf / (k1 + wtf)` rises with tf but approaches 1, so repeats help less and less. k1 sets how fast that happens. For `apple` in D1 (tf 2, length equal to the average, so wtf = 2):

| k1 | wtf / (k1 + wtf) | score |
|---|---|---|
| 0 | 1.0000 | 0.9808 (tf no longer matters: binary) |
| 1.2 | 0.6250 | **0.6130** (SPEC) |
| 2.0 | 0.5000 | 0.4904 |

Larger k1 makes tf count for longer before saturating. k1 must be ≥ 0.

### b: length normalization

The divisor `1 - b + b * len / avglen` penalises fields longer than average and boosts shorter ones. With tf 1 for `banana` in D2 (length 2, average 3), and tf 3 for `cherry` in D3 (length 4):

| b | D2 divisor | D2 wtf | D2 score | D3 divisor | D3 wtf | D3 score |
|---|---|---|---|---|---|---|
| 0 | 1.0000 | 1.0000 | 0.2136 | 1.0000 | 3.0000 | 0.3357 |
| 0.75 | 0.7500 | 1.3333 | **0.2474** | 1.2500 | 2.4000 | 0.3133 |
| 1 | 0.6667 | 1.5000 | 0.2611 | 1.3333 | 2.2500 | 0.3065 |

- b = 0 ignores length.
- b = 1 divides tf by the relative length.
- b must be in [0, 1].

It can be one number or a per-field mapping (`{"title": 0.0, "body": 1.0}`); fields not listed keep 0.75.

### Field weights w_f

A field's weight multiplies its normalized tf before saturation. One occurrence at average length:

- In the title: wtf = 2.5, saturation 0.6757.
- In the body: wtf = 1.0, saturation 0.4545.

Because saturation applies to the sum over fields, a term in both title and body counts as one strong signal, not two separate scores. That is the point of BM25F.

- Weights must be ≥ 0.
- A field with weight 0, or not listed, is not scored at all and does not count toward df.

### Fields whose average length is 0

If `avg_field_len[f]` is 0 or missing, field f is skipped: no unit has text in it, and dividing by it is undefined. Postings in a skipped field are ignored, so a term found only there matches nothing. A test also gives a `doc_title` posting with average 0 and checks that it is ignored.

## Repeated query terms

`Ranker.rank` receives `postings: Mapping[str, Sequence[Posting]]`. A mapping has each term once, so a term cannot be counted twice. The `rank_terms` helper builds that mapping from a list of terms. It drops repeats and empty strings and keeps first-seen order.

## Explanations

Each `ScoredUnit.terms` holds one `TermScore(term, idf, weighted_tf, score)` per query term that matched the unit, in the order of the `postings` mapping (query order when built by `rank_terms`). Terms with no match in the unit are not listed.

`ScoredUnit.score` is `math.fsum` of those contributions. It is the correctly rounded sum, so it does not depend on the order terms were added, and the explanation always adds up to the score. A test checks this for every unit.

## Ties

Units are sorted by `(-score, unit_id)`. Equal scores are ordered by ascending `unit_id`, as the SPEC requires. The input order of postings or terms does not change the result; tests reverse both and compare.

## Input requirements and errors

- `lengths` must contain every unit that has a posting in a scored field, with a length ≥ 1 for that field. A missing unit or length raises `ValueError`. Silently using length 0 would inflate the score. B3's `field_lengths` always returns all four fields for existing units, and the length of a field with a posting is at least 1.
- Postings with no positions (tf 0) are ignored.
- Invalid parameters (k1 < 0, b outside [0, 1], unknown field names, negative weights) raise `ValueError` in the constructor.
- An empty `postings` mapping, an empty corpus (N = 0), or terms with no postings all return `[]`.

## Baselines

The SPEC lists two baselines for the evaluation. They use the same inputs and ordering rules.

### TermOverlap

- Score = number of distinct query terms present in the unit, over `fields` (default: all four).
- Each match contributes `TermScore(term, idf=1.0, weighted_tf=<raw tf summed over fields>, score=1.0)`.

### TfIdfCosine

Cosine similarity in the style of the SMART lnc.ltc scheme:

```text
document weight of t in u:  1 + ln tf(t, u)        (tf summed over `fields`)
query weight of t:          idf(t) = ln(N / df(t))
score(u) = sum_t idf(t) * (1 + ln tf) / (|q| * |d_u|)
```

- `|q| = sqrt(sum idf²)` over the distinct query terms that have postings.
- `|d_u|` is the length of the unit's **whole** document vector, over every term in the unit, not just query terms. The `Ranker` inputs carry only the query terms' postings, so the norms are a **constructor argument**: `TfIdfCosine(norms: Mapping[int, float], fields=...)`. Use `unit_vector_norm(tfs)` with the tf of every term in the unit, summed over the same `fields`.
- A unit without a positive norm raises `ValueError`.
- A term in every unit has idf 0 and contributes 0. If every query term is like that, matching units are returned with score 0.

Worked example (also a test): N = 4. Unit 1 has `apple` tf 2, `banana` 1 and `kiwi` 1, so `|d_1| = sqrt((1+ln 2)² + 1 + 1) = 2.2061`. Unit 2 has `banana` tf 3 and `plum` 1, so `|d_2| = 2.3247`. The query is `apple banana`: idf ln 4 and ln 2, `|q| = 1.5499`. The scores are 0.8892 for unit 1 and 0.4037 for unit 2.

## `rank_terms`

`rank_terms(reader, ranker, collection_id, terms, space)` reads `stats`, one `postings` call per distinct term in the given space (`"exact"` or `"stem"`), and `field_lengths` for the matching units, then calls `ranker.rank`. It uses only the frozen `IndexReader` protocol.

It is a convenience, not the search service. B6 still owns query parsing, phrase filtering, stop-word handling, choosing the space and pagination, and may load postings itself. Space handling belongs to the reader: the rankers see only term → postings.

## Known limitations

- **No caching.** idf and per-field data are recomputed on every `rank` call.
- **Explanations show final contributions only.** Per-field tf and length are not exposed, because `TermScore` has no fields for them.
- **TfIdfCosine needs norms the index cannot yet provide.** B3's interface has no "all terms of a unit" query, so the benchmark (B9) must compute norms some other way or propose a repository method.
- **Untuned parameters.** k1, b and the weights are the SPEC starting values; B9's dev split is meant to tune them.
- **Phrase contribution is undefined here.** Phrase words contribute as ordinary terms (SPEC); any phrase-specific boost would be a B6 or later decision.
