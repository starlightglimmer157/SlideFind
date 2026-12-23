# Analysis decisions (B2)

Status: implemented in `slidefind/analysis/`. Contracts in `slidefind/models.py` (`Token`, `Analyzer`) are unchanged.

## Boundaries

The analyzer turns one string into a list of `Token`s. It knows nothing about files, parsing, SQLite, ranking or HTTP. A test parses the imports of every module in the package and fails if any imports `sqlite3`, `pathlib`, `os`, a parsing library, FastAPI, or another `slidefind` package besides `models`.

```text
slidefind/analysis/
  normalize.py   superscripts, NFKC, apostrophes, hyphen joining, with an offset map
  analyzer.py    TextAnalyzer, ordered rules, stemming, STOPWORDS, PROTECTED_WORDS
  __main__.py    python -m slidefind.analysis ["text" ...]: prints tokens
```

`normalize.py` is not in the SPEC file list. It holds the offset-mapping code so `analyzer.py` stays about the rules.

## Pipeline

In SPEC order. Steps 1-3 produce a normalized string in which every character records the span of original characters it came from.

1. **Superscripts.** A run of superscript characters becomes `^` plus their ASCII forms: `n²` → `n^2`, `x⁻¹` → `x^-1`, `2ⁿ` → `2^n`. This uses an explicit table, not NFKC, because NFKC turns `²` into `2` (losing the exponent) and the superscript minus into U+2212, not `-`.
2. **NFKC.** Ligatures (`ﬁ` → `fi`), fullwidth forms (`ＴＣＰ` → `TCP`), compatibility characters (`①` → `1`), composed accents (`e` + U+0301 → `é`), non-breaking and ideographic spaces → space.
3. **Apostrophes.** U+2019 (curly) and U+02BC are mapped to `'`. NFKC leaves both unchanged, so without this `Dijkstra’s` would not match `Dijkstra's`. This is an addition to the SPEC steps, made because the SPEC requires the curly-apostrophe case to work.
4. **Hyphenated line breaks.** A hyphen (`-`, U+2010, or soft hyphen U+00AD), optional spaces or tabs, a line break (`\n`, `\r\n`, `\r`), and optional spaces or tabs are removed when there is a letter before and a **lowercase** letter after: `algo-\nrithm` → `algorithm`. A lone soft hyphen is always removed, because it is invisible in the source.
5. **Scan** with the ordered rules below.
6. **Casefold.** `str.casefold()`, then NFKC again, so the folded form is itself normalized (`Straße` → `strasse`).
7. **Stem** (see Stemming).

### Why the hyphen join looks at case

Joining `TCP-\nIP` into `tcpip` is wrong, and joining `algo-\nrithm` is right. With no dictionary, the case of the next letter is the cheapest reliable signal. The SPEC says never to decide by letter case "or queries and documents will disagree". This rule cannot cause that disagreement: it only fires on a line break, and the same function processes both queries and documents.

The cost is that a real hyphenated compound broken at its hyphen with a lowercase continuation (`well-\nknown`) becomes one word, `wellknown`.

## Ordered rules

The normalized string is scanned left to right. At each position the first rule that matches wins. Anything no rule matches (spaces, punctuation, symbols) separates tokens.

| # | Rule | Example | Exact tokens (position) |
|---|---|---|---|
| 1 | Protected symbol terms `c++`, `c#`, `f#`, any case, not touching letters, digits, `+` or `#` | `C++, C#` | `c++`(0) `c#`(1) |
| 2 | Big-O compound: `O(` or `o(` not preceded by a letter or digit, balanced parentheses, nesting allowed | `O(n log n)` | `o(nlogn)`(0) `o`(0) `n`(1) `log`(2) `n`(3) |
| 3 | A*: one capital A-Z followed by `*`, not touching word characters or `*` | `A*` | `a*`(0) |
| 4 | Slash compound: two or more alphanumeric runs joined by `/` | `TCP/IP` | `tcp/ip`(0) `tcp`(0) `ip`(1) |
| 5 | Dotted number | `3.14`, `192.168.0.1` | kept whole |
| 6 | Identifier: alphanumeric runs joined by `_` or `^` (optional sign after `^`) | `x_i`, `n^2`, `x^-1` | kept whole |
| 7 | Word: alphanumeric run, internal apostrophes allowed; a final `'s` is dropped | `Dijkstra's`, `don't` | `dijkstra`, `don't` |

"Alphanumeric" includes combining marks (Unicode Mn, Mc, Me). Python's `\w` does not match them, which would split words in scripts such as Devanagari at every vowel sign. Since the mark-aware pattern is about four times slower, it is used only when the text contains a mark. Both pattern sets give identical results on text without marks.

A possessive `'s` directly after a compound, protected term or identifier is also skipped (`TCP/IP's` → `tcp/ip`, `tcp`, `ip`).

### Compounds and positions

From the SPEC: parts take consecutive positions, a compound shares the first part's position, and later words continue after the last part.

- The compound token is emitted first, then its parts in order.
- The compound's exact form is the casefolded surface with whitespace removed (`O(V + E)` → `o(v+e)`). Its stem is the same string.
- **Big-O parts** are `o` plus every single-position token inside the parentheses, found with rules 1, 3, 5, 6 and 7 (no nested compounds). `O(n²)` → `o(n^2)`, `o`, `n^2`.
- **Slash parts** are the pieces between slashes, each stemmed on its own: `inputs/outputs` → `inputs/outputs`, `inputs`→`input`, `outputs`→`output`.
- Positions in a field are contiguous from 0, with no gaps. **Field length = number of distinct positions = highest position + 1.** Compound tokens never add a position. That is what the SPEC means by "length counts word positions, not the extra compound tokens".

### Big-O details

- `o(` is accepted as well as `O(`, so a lowercase query matches.
- Content may contain letters, digits, spaces, tabs, combining marks, and the symbols `+ - * / ^ . , ! | _ '`, `·` and `×`. Any other character (a line break, `=`, `;`), or a missing closing parenthesis, makes it not Big-O.
- Content is at most 64 characters. This bounds the lookahead, so a stray `O(` costs constant work.
- Empty content (`O()`) is not Big-O.
- If it is not Big-O, `O` is an ordinary one-letter word and scanning continues after it: `O( unbalanced` → `o`, `unbalanced`.

### A* is case-sensitive

The SPEC rule is "only a standalone capital followed by `*`". This is the one place where the analyzer decides by letter case. Consequences:

- `a*b` → `a`, `b` (correct: multiplication or a regex, not A*).
- A lowercase query `a* search` → `a`, `search`. It does **not** match a document's `A*`, and because `a` is a stop word, that query becomes just `search` for bare terms.

This follows the SPEC as written. A query typed in lowercase is common, so this is worth the owner's review (see the B2 handoff).

## Stemming

- Snowball English (Porter2), via `snowballstemmer` 3.2.1, pure-Python implementation. PyStemmer is not installed.
- Only tokens whose exact form is **alphabetic** (`str.isalpha()`) and **at least 4 characters** are stemmed. Decisions use the casefolded form only, so case never changes a stem.
- Not stemmed: anything with digits, apostrophes or symbols (`ipv4`, `don't`, `c++`, `x_i`, `3.14`), compounds, and the protected words.
- **Protected words:** `bayes`, `dbms`, `rdbms`, `gauss`, `pandas`, `numpy`, `scipy`, `keras`, `redis`, `jenkins`, `kubernetes`, `postgres`, `windows`, `macos`, `https`, `aws`, `news`, `lisp`. The SPEC names `dbms` and `bayes` "and so on". The rest are my choice: each is a technical name that Snowball would merge with an unrelated word (`bayes` → `bay`, `pandas` → `panda`, `windows` → `window`) or truncate (`kubernetes` → `kubernet`). The list is a starting point for the owner to edit.
- Stemming is the same for every language: the English stemmer runs on any alphabetic token. It leaves non-Latin scripts unchanged.
- Snowball stemmer objects keep per-call state, so each thread gets its own instance. Results are cached (`lru_cache`, 200,000 entries).

## Stop words

`STOPWORDS` is Lucene's default English set (33 words: `a an and are as at be but by for if in into is it no not of on or such that the their then there these they this to was will with`). `analyze()` never drops them. The SPEC puts removal in the query parser, for bare terms only, and only when something else remains. A small list was chosen so stop-word removal is conservative.

## Offsets

`Token.start` and `Token.end` are offsets into the string passed to `analyze()`. Every normalized character maps to a source span:

- Unchanged characters map to themselves.
- A character produced by expanding one source character (`ﬁ` → `f`, `i`; `²` → `^`, `2`) maps to that character's span.
- A starter plus its combining marks is normalized as one segment and maps to the whole segment.
- If NFKC composes across segments (Hangul jamo `ᄀ` + `ᅡ` → `가`), the whole whitespace-delimited chunk is used. That is coarser but still correct.
- Characters removed by hyphen joining are skipped, so a joined word's span covers `algo-\nrithm` including the hyphen and break.

A token's span runs from the first source character of its first normalized character to the last of its last. The possessive `'s` is not part of the span (`Dijkstra`), which is what the snippet highlighter needs.

The property tested on a mixed corpus (ligatures, fullwidth, decomposed accents, Hangul, Devanagari, Cyrillic, CJK, superscripts, hyphenation, soft hyphens) is: `0 <= start < end <= len(text)`, and analyzing `text[start:end]` again produces the same exact term.

## Complexity

Linear in the input length:

- Normalization: one pass per stage. ASCII text, and text that is already NFKC, skips the per-character work entirely. Otherwise NFKC runs per whitespace-delimited chunk, and only chunks that change are processed per character.
- Scanning: each regex search starts where the previous token ended. No rule can backtrack more than a token's length, and Big-O lookahead is capped at 64 characters.
- The offset map is two integer lists the length of the normalized text, allocated only when normalization changes something.

Single timing runs on this machine (Python 3.12, not a benchmark). The rows grow linearly:

| Input | 250k chars | 500k | 1M |
|---|---|---|---|
| English technical text | 0.28 s | 0.64 s | 1.32 s |
| Ligatures, fullwidth, ß, superscripts, hyphenation | 0.90 s | 2.01 s | 3.91 s |
| Devanagari (mark-aware rules) | 0.62 s | 1.26 s | 2.54 s |
| `O(` repeated (all unbalanced) | 1.71 s | 3.77 s | 7.55 s |
| `a/` repeated (one compound) | 0.57 s | 1.34 s | 2.80 s |
| `O(n ` repeated | 1.51 s | 2.91 s | 5.88 s |

A single page or slide is usually a few kilobytes, so per-unit cost is small.

## Versioning

`TextAnalyzer.version` is `analyzer-<RULES_VERSION>/snowball-english-<snowballstemmer version>/unicode-<unicodedata version>`, currently `analyzer-1/snowball-english-3.2.1/unicode-15.0.0`.

The Unicode version is included because NFKC, casefolding and the letter and mark classes come from Python's Unicode database, which changes between Python releases (3.11 ships Unicode 14.0, 3.12 ships 15.0). Changing the Python version therefore changes the fingerprint and forces a reindex, which is correct because tokens can change.

`RULES_VERSION` must be bumped by hand whenever a rule, the stop-word list or the protected-word list changes.

## Known limitations

- **Lowercase `a*`** is not A* (see above).
- **Hyphen joining** merges real compounds split at their hyphen when the next line starts lowercase (`well-\nknown` → `wellknown`). It does not join when the next line starts with a capital or digit.
- **NFKC compatibility mappings** can glue symbols onto words: `word™` → `wordtm`. `½` → `1`, `2` (both mapped to the `½` span), `①` → `1`.
- **No word segmentation for CJK or Thai.** A run of ideographs is one token, so `東京大学` does not match `東京`.
- **Zero-width joiner and non-joiner** (used inside words in Persian and some Indic text) split words.
- **`C++17`, `C#9`** are not protected terms (`c`, `17`), because the protected rule requires no digit after it.
- **Versions such as `v1.2`** → `v1`, `2`. Only purely numeric dotted forms are kept whole.
- **URLs, e-mail addresses and file paths** get no special handling. Paths become slash compounds (`usr/local/bin`).
- **Fractions and dates** with slashes are slash compounds (`1/2` → `1/2`, `1`, `2`).
- **Big-O parts** are single-position tokens only: `O(n/k)` gives parts `o`, `n`, `k`, not a nested slash compound.
- **One stemmer for all languages.** The English stemmer runs on any alphabetic token.
- **Stem cache memory.** The `lru_cache` holds up to 200,000 word/stem pairs, roughly tens of megabytes at the limit. It is not measured.
