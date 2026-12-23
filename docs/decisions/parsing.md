# Parsing decisions (B1)

Status: implemented in `slidefind/parsing/`. Contracts in `slidefind/models.py` are unchanged.

## Architecture and boundaries

Parsing turns one file into one `ParsedDocument`. It does not tokenize, stem, score, touch SQLite, or know about HTTP.

```text
slidefind/parsing/
  common.py     file checks, limits, text cleanup, warning codes (no third-party parsing library)
  pdf.py        PdfParser   (pypdfium2)
  pptx.py       PptxParser  (python-pptx)
  registry.py   ParserRegistry, default_registry()
  __main__.py   python -m slidefind.parsing <folder>: per-file summary
```

`common.py` is not in the module list of `docs/SPEC.md`. It exists so the two parsers share one set of file checks instead of duplicating them.

A test (`test_parsing_package_does_not_depend_on_analysis_or_storage`) parses the imports of every module in the package and fails if any imports `sqlite3`, `snowballstemmer`, `fastapi`, `uvicorn`, or the `slidefind` packages `analysis`, `index`, `ranking`, `indexing`, `search`, `api` or `web`.

Both parsers satisfy the `Parser` protocol: `extensions`, `version`, and `parse(path) -> ParsedDocument`.

## Libraries

| Purpose | Library | Version used | Notes |
|---|---|---|---|
| PDF | pypdfium2 | 5.16.0 (PDFium 161.0.8216.0) | Permissive licence. PDFium is not thread-safe. |
| PPTX | python-pptx | 1.0.2 (lxml 6.2.1) | Loads the whole package into memory. |

Both are pinned exactly in `pyproject.toml` by B0. No dependency was added in B1.

`Parser.version` includes the library version, for example `pdf-1/pypdfium2-5.16.0` and `pptx-1/python-pptx-1.0.2`. The index fingerprint is parser version plus analyzer version (SPEC, "Index and persistence"), so upgrading a parsing library forces a reindex, which is correct because extracted text can change. The leading `pdf-1` / `pptx-1` is bumped by hand when our own extraction logic changes.

## Output shape

Every `ParsedUnit` carries all four fields (`doc_title`, `title`, `body`, `notes`), with `""` for an empty one. The contract says a missing field means empty. Always filling them in gives one predictable shape, so downstream code can read `fields["body"]` without a default.

`doc_title` is set on every unit to `ParsedDocument.title`, for both PDF and PPTX. The SPEC states this for PPTX only. It is applied to PDF as well, because the field exists for ranking and a PDF title is useful there too. If this is unwanted, it is a one-line change in `pdf.py`.

`ParsedDocument.title` is the metadata title if it is non-empty after trimming, otherwise the filename stem (`week 3.pptx` becomes `week 3`).

Unit numbers start at 1 and have no gaps. `kind` is `"page"` for PDF and `"slide"` for PPTX.

Text is cleaned by `clean_text`: line endings become `\n`, NUL characters are removed, vertical tabs (python-pptx's soft line break) become `\n`, lone UTF-16 surrogates are replaced (they cannot be stored as UTF-8), and surrounding whitespace is trimmed. Case, punctuation, hyphens, and line breaks inside a paragraph are left alone. The analyzer (B2) joins words hyphenated across line breaks, so the line breaks must survive parsing.

## Metadata

Metadata is `Mapping[str, str]`. Keys are lowercase and shared where the formats overlap. Empty values are omitted.

| Key | PDF source | PPTX source |
|---|---|---|
| `title` | Title | core title |
| `author` | Author | core author |
| `subject` | Subject | core subject |
| `keywords` | Keywords | core keywords |
| `creator`, `producer` | Creator, Producer | not present |
| `last_modified_by` | not present | core last modified by |
| `created`, `modified` | CreationDate, ModDate (raw PDF date string, e.g. `D:20000101000000+00'00'`) | core created, modified (ISO 8601) |

PDF dates are passed through as written. Converting them is left to whoever needs them.

## PDF

- One unit per page. Page text goes in `body`. `title` is always empty.
- Text comes from `page.get_textpage().get_text_range()`. Reading order is whatever PDFium reports.
- PDFium objects for a page are closed as soon as the page is read, so memory does not grow with page count beyond the extracted text itself.
- All PDFium calls run under a module-level lock, so even concurrent callers are serialised (PDFium is not thread-safe). The indexing pipeline should still parse serially, as the SPEC says.
- A page with no text and at least one image object (searched through nested form objects) is an image-only page. The unit is kept with an empty body and a warning is added. A page with no text and no images is a blank page: kept, no warning.
- No OCR is performed.
- A password-protected PDF (PDFium error code 4) raises `ParseError`. A PDF that is encrypted but opens with an empty password is parsed normally.

## PPTX

- One unit per slide, in the order of the presentation's slide list, not the order of the `slideN.xml` file names. A test reorders the slides to prove it.
- `title`: the text of the slide's title placeholder (title or centre-title), with line breaks collapsed to spaces. No title placeholder gives `""`; nothing is invented.
- `body`: text frames of every other shape, in shape order (z-order in the file), one text frame per line group, joined with `\n`. The title placeholder is excluded so its text is not counted twice (it has its own weighted field).
- Grouped shapes are traversed recursively. Nesting deeper than 32 levels raises `ParseError`, which only a hostile or generated file would reach.
- Tables go in `body`, one line per row, cells separated by a tab. Empty cells are dropped, and rows with no text are dropped. Tab was chosen over `|` so no punctuation character is introduced for the analyzer to interpret.
- `notes`: the speaker-notes body placeholder text. The notes slide is only read when the slide already has one, because python-pptx would otherwise create an empty notes slide in memory. The parser never writes to the file.
- Slide-number, date, and footer placeholders are skipped. They repeat on every slide and carry no content.
- Hidden slides are included.
- An empty presentation (zero slides) is a valid result: no units and one `no_slides` warning.

## Warnings

A warning is a string of the form `"<code>: <detail>"`. They never indicate failure.

| Code | Format | When |
|---|---|---|
| `image_only_page` | PDF | A page has no extractable text but contains images. |
| `no_slides` | PPTX | The presentation contains zero slides. |

There is no PDF equivalent of `no_slides`: PDFium refuses to open a PDF with zero pages, so that case is a `ParseError` (see Errors), not a warning.

## Errors

Every failure raises `slidefind.models.ParseError` with a message that names the file and the reason. No other exception type leaves `parse()`: each parser wraps its work and converts anything unexpected into `ParseError` (chained with `from`, so the original is still visible in a traceback). Tests force `RuntimeError`, `ValueError`, `KeyError`, `MemoryError`, `OSError`, `ZeroDivisionError` and `LookupError` at the library boundary and check that only `ParseError` comes out.

A failure is never returned as an empty document. Zero units with a warning means the file was read successfully and was empty. A `ParseError` means it could not be read.

| Situation | Result |
|---|---|
| File name starts with `~$` (Office lock file) | `ParseError`: "Office temporary lock file" |
| Extension not handled by this parser | `ParseError`: unsupported extension, naming what the parser handles |
| File missing, a directory, or unreadable | `ParseError` with the reason |
| Zero bytes | `ParseError`: "empty (zero bytes)" |
| Larger than the file size limit | `ParseError`: too large |
| Content does not match the extension | `ParseError`: says what the content looks like (PDF, ZIP/Office, unrecognised) |
| PDF corrupt, truncated, or with zero pages | `ParseError`: corrupt or not a readable PDF |
| PDF password-protected | `ParseError`: password-protected |
| PPTX corrupt, not a ZIP, or ZIP without a presentation | `ParseError`: corrupt or not a valid PowerPoint presentation |
| PPTX password-protected or old binary `.ppt` | `ParseError`: both appear as an OLE file; message says neither is supported |
| More pages or slides than the limit | `ParseError`: names the count and the limit |
| PPTX expands beyond the unpacked-size limit | `ParseError` |
| Any single page or slide fails to extract | `ParseError` for the whole file |

The last row is a deliberate choice: a document with an unreadable page is rejected rather than indexed with a hole in it. The alternative is to keep the unit with an empty body and a warning. That would make more files searchable but would hide a real failure, so it was not chosen. It can be revisited by the owner.

The registry offers two paths for unwanted files. `supports(path)` is `False` for lock files and unknown extensions, so a scanner can skip them quietly. `parse(path)` on the same files raises `ParseError`, so a direct caller is told why.

## Limits

Constructor arguments, with these defaults:

| Limit | Default | Applies to |
|---|---|---|
| `max_file_bytes` | 512 MiB | both |
| `max_units` | 10,000 pages or slides | both |
| `max_uncompressed_bytes` | 1 GiB | PPTX only (zip-bomb guard) |
| group nesting depth | 32 (constant) | PPTX |

These are guards against runaway work, not tuned values. They are the first thing to change if real documents hit them.

## Known limitations

- **Image-only PDFs are not searchable.** There is no OCR. The page is kept so page numbers stay correct, and a warning is recorded. A scanned page drawn with vector paths or glyph outlines, not images, is reported as blank with no warning.
- **PDF reading order** is PDFium's. Multi-column pages and some tables can come out interleaved. Page text is not re-flowed.
- **PDF tables and layout** are not reconstructed. PDF has no table concept; text is extracted as it appears.
- **Memory on huge files.** PDF text is read page by page, but the extracted text of all pages is kept in memory in the returned document. python-pptx loads the entire package into memory with lxml, so a PPTX costs several times its file size in RAM. The limits above bound this but do not remove it.
- **Charts, SmartArt, embedded objects, images (including alt text), comments, and text in slide masters or layouts** are not extracted.
- **Old binary `.ppt`, `.pptm`, `.potx`, `.ppsx`** are not handled. Only `.pptx` is registered.
- **Default metadata titles.** A metadata title such as the one a template pre-fills is used as written. There is no attempt to detect junk titles like "PowerPoint Presentation" or "Microsoft Word - draft.docx".
- **Encrypted files with an empty user password** (PDF) are parsed. Encrypted PPTX cannot be told apart from legacy `.ppt` by header, so both are rejected with one combined message.
- **Reading a file while it is being written** can produce a corrupt-file error or a truncated parse. The indexing pipeline (B5) re-checks size and modification time around the parse, as the SPEC describes.
- **Malformed PDFs that PDFium can repair** are parsed with whatever PDFium recovers. This is PDFium's behaviour, not a decision here.
- **No timeouts.** A pathological file can take long. Nothing interrupts a running parse.
