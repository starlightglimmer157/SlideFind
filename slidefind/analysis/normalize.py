"""Normalization with an offset map back to the original string.

Stages, in SPEC order: map superscripts, NFKC, then join words hyphenated
across line breaks. Every character of the result carries the half-open span
of original characters it came from, so token offsets can be translated back.

All work is linear in the length of the input.
"""

import re
import unicodedata
from dataclasses import dataclass

# Superscript characters and their ASCII forms. An explicit table rather than
# NFKC, because NFKC maps the superscript minus to U+2212, not "-".
SUPERSCRIPT_MAP: dict[str, str] = {
    "\u2070": "0", "\u00b9": "1", "\u00b2": "2", "\u00b3": "3", "\u2074": "4",
    "\u2075": "5", "\u2076": "6", "\u2077": "7", "\u2078": "8", "\u2079": "9",
    "\u207a": "+", "\u207b": "-", "\u207c": "=", "\u207d": "(", "\u207e": ")",
    "\u207f": "n", "\u2071": "i",
}  # fmt: skip
SUPERSCRIPTS = frozenset(SUPERSCRIPT_MAP)

# Apostrophe look-alikes that NFKC leaves alone. Mapped 1:1 to "'".
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u02bc": "'"})

# A hyphen (or soft hyphen) at a line break between letters. Joined only when
# the next word starts with a lowercase letter; see docs/decisions/analysis.md.
_HYPHEN_BREAK = re.compile(
    r"(?<=[^\W\d_])[-\u2010\u00ad][ \t]*(?:\r\n|\r|\n)[ \t]*(?=[^\W\d_])|\u00ad"
)
_CHUNKS = re.compile(r"\s+|\S+")


@dataclass(frozen=True)
class Normalized:
    """Normalized text and, per character, its span in the original string.

    ``starts`` and ``ends`` are ``None`` when the text is unchanged, meaning
    offsets are identical in both strings.
    """

    text: str
    starts: list[int] | None
    ends: list[int] | None

    def original_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a non-empty normalized span [start, end) to the original string."""
        if self.starts is None or self.ends is None:
            return start, end
        return self.starts[start], self.ends[end - 1]


def normalize(original: str) -> Normalized:
    text, starts, ends = _map_superscripts(original)
    text, starts, ends = _nfkc(text, starts, ends)
    text = text.translate(_APOSTROPHES)  # 1:1, the map is unchanged
    text, starts, ends = _join_hyphenated(text, starts, ends)
    return Normalized(text, starts, ends)


Map = list[int] | None


def _map_superscripts(original: str) -> tuple[str, Map, Map]:
    """n² -> n^2. A run of superscripts becomes '^' plus their ASCII forms."""
    if original.isascii() or not any(ch in SUPERSCRIPTS for ch in original):
        return original, None, None
    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i, n = 0, len(original)
    while i < n:
        if original[i] in SUPERSCRIPTS:
            j = i
            while j < n and original[j] in SUPERSCRIPTS:
                j += 1
            piece = "^" + "".join(SUPERSCRIPT_MAP[ch] for ch in original[i:j])
        else:
            j = i + 1
            piece = original[i]
        out.append(piece)
        starts.extend([i] * len(piece))
        ends.extend([j] * len(piece))
        i = j
    return "".join(out), starts, ends


def _nfkc(text: str, starts: Map, ends: Map) -> tuple[str, Map, Map]:
    if text.isascii() or unicodedata.is_normalized("NFKC", text):
        return text, starts, ends

    out: list[str] = []
    local_starts: list[int] = []
    local_ends: list[int] = []
    for chunk_match in _CHUNKS.finditer(text):
        a, b = chunk_match.span()
        chunk = chunk_match.group()
        if unicodedata.is_normalized("NFKC", chunk):
            out.append(chunk)
            local_starts.extend(range(a, b))
            local_ends.extend(range(a + 1, b + 1))
            continue
        pieces, p_starts, p_ends = _nfkc_by_segment(chunk, a)
        joined = "".join(pieces)
        if joined != unicodedata.normalize("NFKC", chunk):
            # Composition crossed a segment boundary (for example Hangul jamo).
            # Map every output character of this chunk to the whole chunk.
            joined = unicodedata.normalize("NFKC", chunk)
            p_starts = [a] * len(joined)
            p_ends = [b] * len(joined)
        out.append(joined)
        local_starts.extend(p_starts)
        local_ends.extend(p_ends)

    result = "".join(out)
    if result != unicodedata.normalize("NFKC", text):  # pragma: no cover - defensive
        result = unicodedata.normalize("NFKC", text)
        local_starts = [0] * len(result)
        local_ends = [len(text)] * len(result)
    return (
        result,
        _compose(local_starts, starts, ends, True),
        _compose(local_ends, starts, ends, False),
    )


def _nfkc_by_segment(chunk: str, offset: int) -> tuple[list[str], list[int], list[int]]:
    """Normalize a starter plus its combining marks as one segment."""
    pieces: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    i, n = 0, len(chunk)
    while i < n:
        j = i + 1
        while j < n and unicodedata.combining(chunk[j]):
            j += 1
        piece = unicodedata.normalize("NFKC", chunk[i:j])
        pieces.append(piece)
        starts.extend([offset + i] * len(piece))
        ends.extend([offset + j] * len(piece))
        i = j
    return pieces, starts, ends


def _join_hyphenated(text: str, starts: Map, ends: Map) -> tuple[str, Map, Map]:
    removals: list[tuple[int, int]] = []
    for match in _HYPHEN_BREAK.finditer(text):
        a, b = match.span()
        if b - a == 1:  # a lone soft hyphen: invisible, always removed
            removals.append((a, b))
        elif b < len(text) and text[b].islower():
            removals.append((a, b))
        elif text[a] == "\u00ad":
            removals.append((a, a + 1))
    if not removals:
        return text, starts, ends

    if starts is None or ends is None:
        starts = list(range(len(text)))
        ends = list(range(1, len(text) + 1))
    out: list[str] = []
    new_starts: list[int] = []
    new_ends: list[int] = []
    previous = 0
    for a, b in removals:
        out.append(text[previous:a])
        new_starts.extend(starts[previous:a])
        new_ends.extend(ends[previous:a])
        previous = b
    out.append(text[previous:])
    new_starts.extend(starts[previous:])
    new_ends.extend(ends[previous:])
    return "".join(out), new_starts, new_ends


def _compose(local: list[int], starts: Map, ends: Map, is_start: bool) -> list[int]:
    """Translate positions in an intermediate string to the original string."""
    if starts is None or ends is None:
        return local
    if is_start:
        return [starts[i] for i in local]
    return [ends[i - 1] for i in local]
