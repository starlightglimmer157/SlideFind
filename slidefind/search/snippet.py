"""Snippets: plain text around the best matches, with highlight offsets.

SPEC: re-analyze the stored unit text, pick the window of about 200
characters with the most distinct query terms (phrase hits first), and return
plain text plus highlight offsets, never HTML.

Offsets are Python string indices (Unicode code points), half-open
[start, end), relative to ``Snippet.text``.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from slidefind.models import Analyzer, FieldName

from .phrase import phrase_starts, term_offsets
from .query import ParsedQuery, Phrase

SNIPPET_WIDTH = 200
# Fields a snippet may come from, in order of preference when equally good.
# doc_title is left out: it is the same on every unit of a document.
SNIPPET_FIELDS: tuple[FieldName, ...] = ("body", "notes", "title")
ELLIPSIS = "\u2026"
_LINE_CHARACTERS = str.maketrans({"\n": " ", "\r": " ", "\t": " ", "\v": " ", "\f": " "})


@dataclass(frozen=True)
class Snippet:
    text: str
    highlights: tuple[tuple[int, int], ...]
    field: FieldName | None  # where the text came from; None if every field is empty


@dataclass(frozen=True)
class Hit:
    start: int  # offsets into the field text
    end: int
    key: str  # "p<i>" for phrase i, "t:<stem>" for a single term
    is_phrase: bool


def find_hits(
    text: str,
    analyzer: Analyzer,
    terms: Sequence[str],
    phrases: Sequence[Phrase],
) -> list[Hit]:
    """Phrase occurrences and single-term matches in ``text``, sorted by offset.

    Terms are compared in stem space (``token.stem``), phrases in exact space
    (``token.exact``), the same spaces the search used.
    """
    if not text:
        return []
    tokens = analyzer.analyze(text)
    wanted = set(terms)
    hits = [Hit(t.start, t.end, f"t:{t.stem}", False) for t in tokens if t.stem in wanted]

    if phrases:
        positions: dict[str, set[int]] = {}
        spans: dict[int, list[tuple[int, int]]] = {}
        for token in tokens:
            positions.setdefault(token.exact, set()).add(token.position)
            spans.setdefault(token.position, []).append((token.start, token.end))
        for index, phrase in enumerate(phrases):
            offsets = term_offsets(phrase.tokens, "exact")
            length = max(offset for _, offset in offsets)
            for start in sorted(phrase_starts(offsets, positions)):
                covered = [span for p in range(start, start + length + 1) for span in spans[p]]
                hits.append(
                    Hit(
                        min(s for s, _ in covered),
                        max(e for _, e in covered),
                        f"p{index}",
                        True,
                    )
                )
    hits.sort(key=lambda hit: (hit.start, hit.end, hit.key))
    return hits


def _best_window(hits: Sequence[Hit], width: int) -> tuple[tuple[int, int], int, int]:
    """((distinct phrases, distinct terms), first, last+1) of the best window.

    A window starts at a hit and holds every following hit that ends within
    ``width`` characters. Earliest wins ties. Two pointers: linear in hits.
    """
    best: tuple[tuple[int, int], int, int] = ((-1, -1), 0, 0)
    counts: Counter[str] = Counter()
    right = 0
    for left, anchor in enumerate(hits):
        right = max(right, left)
        while right < len(hits) and (
            right == left or hits[right].end <= anchor.start + width
        ):
            counts[hits[right].key] += 1
            right += 1
        score = (
            sum(1 for key in counts if key.startswith("p")),
            sum(1 for key in counts if key.startswith("t:")),
        )
        if score > best[0]:
            best = (score, left, right)
        counts[anchor.key] -= 1
        if counts[anchor.key] == 0:
            del counts[anchor.key]
    return best


def _place(text: str, span_start: int, span_end: int, width: int) -> tuple[int, int]:
    """A window of about ``width`` characters containing [span_start, span_end),
    centred on it, inside the text, not cutting words where avoidable."""
    length = len(text)
    if length <= width:
        return 0, length
    slack = max(0, width - (span_end - span_start))
    start = max(0, span_start - slack // 2)
    end = min(length, max(span_end, start + width))
    start = max(0, min(start, end - width))

    # Move inward to word boundaries, never past the matched span.
    if start > 0 and not text[start - 1].isspace():
        boundary = start
        while boundary < span_start and not text[boundary].isspace():
            boundary += 1
        if boundary < span_start:
            start = boundary
    if end < length and not text[end].isspace():
        boundary = end
        while boundary > span_end and not text[boundary - 1].isspace():
            boundary -= 1
        if boundary > span_end:
            end = boundary
    while start < span_start and text[start].isspace():
        start += 1
    while end > span_end and text[end - 1].isspace():
        end -= 1
    return start, end


def _merge(ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def make_snippet(
    text: str, hits: Sequence[Hit], field: FieldName | None, width: int = SNIPPET_WIDTH
) -> Snippet:
    """Cut the snippet for one field from its hits (possibly none)."""
    if not text:
        return Snippet("", (), field)
    if hits:
        _, first, last = _best_window(hits, width)
        chosen = hits[first:last]
        span_start = min(hit.start for hit in chosen)
        span_end = max(hit.end for hit in chosen)
    else:
        span_start = span_end = 0
    start, end = _place(text, span_start, span_end, width)

    prefix = f"{ELLIPSIS} " if start > 0 else ""
    suffix = f" {ELLIPSIS}" if end < len(text) else ""
    shift = len(prefix) - start
    inside = [(hit.start, hit.end) for hit in hits if hit.start >= start and hit.end <= end]
    highlights = tuple((s + shift, e + shift) for s, e in _merge(inside))
    # Line breaks and tabs become spaces one for one, so offsets are unchanged.
    body = text[start:end].translate(_LINE_CHARACTERS)
    return Snippet(prefix + body + suffix, highlights, field)


def build_snippet(
    fields: Mapping[FieldName, str],
    analyzer: Analyzer,
    query: ParsedQuery,
    width: int = SNIPPET_WIDTH,
) -> Snippet:
    """The best snippet among the unit's body, notes and title.

    Fields are compared by (distinct phrases, distinct terms) in their best
    window; equal fields prefer body, then notes, then title. With no match
    anywhere (a hit only in doc_title, say), the start of the first non-empty
    field is returned without highlights.
    """
    best: tuple[tuple[int, int], FieldName, list[Hit]] | None = None
    for field in SNIPPET_FIELDS:
        text = fields.get(field, "")
        hits = find_hits(text, analyzer, query.highlight_terms, query.phrases)
        if not hits:
            continue
        score = _best_window(hits, width)[0]
        if best is None or score > best[0]:
            best = (score, field, hits)
    if best is not None:
        _, field, hits = best
        return make_snippet(fields[field], hits, field, width)
    for field in SNIPPET_FIELDS:
        if fields.get(field):
            return make_snippet(fields[field], [], field, width)
    return Snippet("", (), None)
