"""Deterministic technical-text analyzer, used identically at index and query time.

Pipeline (docs/SPEC.md, "Text analysis"): map superscripts, NFKC normalize,
join words hyphenated across line breaks, scan with ordered regex rules,
casefold, stem. Offsets always refer to the original string.

Ordered rules, first match at a position wins:

1. protected symbol terms   C++  C#  F#           -> c++  c#  f#
2. Big-O compound           O(n log n)            -> o(nlogn), o, n, log, n
3. A*                       standalone capital + * -> a*
4. slash compound           TCP/IP                -> tcp/ip, tcp, ip
5. dotted number            3.14                  -> 3.14
6. identifier               x_i  n^2  x^-1        -> kept whole
7. word                     Dijkstra's            -> dijkstra (possessive dropped)

Everything else (whitespace, punctuation) separates tokens.
"""

import re
import sys
import threading
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version

import snowballstemmer  # type: ignore[import-untyped]  # no stubs; pyproject.toml belongs to B0

from slidefind.models import Token

from .normalize import Normalized, normalize

# Bump when any rule, list or normalization step changes. The index fingerprint
# includes the analyzer version, so a change forces reindexing.
RULES_VERSION = 1

MIN_STEM_LENGTH = 4
MAX_BIG_O_CONTENT = 64

# Stop words (Lucene's default English set). analyze() never drops them; the
# query parser removes them from bare terms unless nothing else remains.
STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "if", "in",
        "into", "is", "it", "no", "not", "of", "on", "or", "such", "that", "the",
        "their", "then", "there", "these", "they", "this", "to", "was", "will", "with",
    }
)  # fmt: skip

# Never stemmed. Each would otherwise collide with an unrelated word or lose
# its identity (bayes -> bay, pandas -> panda, windows -> window).
PROTECTED_WORDS: frozenset[str] = frozenset(
    {
        "bayes", "dbms", "rdbms", "gauss", "pandas", "numpy", "scipy", "keras",
        "redis", "jenkins", "kubernetes", "postgres", "windows", "macos", "https",
        "aws", "news", "lisp",
    }
)  # fmt: skip

PROTECTED_SYMBOL_TERMS: tuple[str, ...] = ("c++", "c#", "f#")

_BIG_O_SYMBOLS = frozenset(" \t+-*/^.,!|_'\u00b7\u00d7")


def _mark_class() -> str:
    """Regex class of combining marks (Mn, Mc, Me), which \\w does not match.

    Without them, words in scripts such as Devanagari would split at every
    vowel sign. Marks exist in planes 0-1 and in plane 14 only.
    """
    ranges: list[tuple[int, int]] = []
    candidates = list(range(0x20000)) + list(range(0xE0000, min(0xE1000, sys.maxunicode + 1)))
    for code in candidates:
        if unicodedata.category(chr(code)) in ("Mn", "Mc", "Me"):
            if ranges and ranges[-1][1] == code - 1:
                ranges[-1] = (ranges[-1][0], code)
            else:
                ranges.append((code, code))
    body = "".join(
        re.escape(chr(lo)) if lo == hi else f"{re.escape(chr(lo))}-{re.escape(chr(hi))}"
        for lo, hi in ranges
    )
    return f"[{body}]"


_MARK = _mark_class()
_HAS_MARK = re.compile(_MARK)


@dataclass(frozen=True)
class _Rules:
    master: re.Pattern[str]
    atom: re.Pattern[str]  # single-position rules: inside compounds, fallback for "O("
    alnum: re.Pattern[str]


def _compile_rules(alnum: str) -> _Rules:
    protected = r"(?<![\w+#])(?i:c\+\+|c\#|f\#)(?![\w+#])"
    big_o_open = r"(?<![^\W_])[Oo]\("
    a_star = r"(?<![\w*])[A-Z]\*(?![\w*])"
    slash = rf"(?<![^\W_])(?<!/){alnum}+(?:/{alnum}+)+"
    number = r"\d+(?:\.\d+)+"
    ident = rf"{alnum}+(?:(?:_|\^[-+]?){alnum}+)+"
    word = rf"{alnum}+(?:'{alnum}+)*"
    master = re.compile(
        rf"(?P<protected>{protected})|(?P<bigo>{big_o_open})|(?P<astar>{a_star})"
        rf"|(?P<slash>{slash})|(?P<number>{number})|(?P<ident>{ident})|(?P<word>{word})"
    )
    atom = re.compile(
        rf"(?P<protected>{protected})|(?P<astar>{a_star})"
        rf"|(?P<number>{number})|(?P<ident>{ident})|(?P<word>{word})"
    )
    return _Rules(master, atom, re.compile(alnum))


# Two equivalent rule sets. "Alnum" means letter or digit, plus combining mark
# in the second set. The plain set is about 4x faster and gives identical
# results on text without combining marks, so it is used whenever possible.
_PLAIN_RULES = _compile_rules(r"[^\W_]")
_MARK_RULES = _compile_rules(rf"(?:[^\W_]|{_MARK})")
_WHITESPACE = re.compile(r"\s+")


def _library_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:  # pragma: no cover - dependency is pinned
        return "unknown"


ANALYZER_VERSION = (
    f"analyzer-{RULES_VERSION}"
    f"/snowball-english-{_library_version('snowballstemmer')}"
    f"/unicode-{unicodedata.unidata_version}"
)

# Snowball stemmer objects keep per-call state, so each thread gets its own.
_stemmers = threading.local()


@lru_cache(maxsize=200_000)
def _stem_word(word: str) -> str:
    stemmer = getattr(_stemmers, "english", None)
    if stemmer is None:
        stemmer = snowballstemmer.stemmer("english")
        _stemmers.english = stemmer
    result: str = stemmer.stemWord(word)
    return result


def fold(surface: str) -> str:
    """Casefold, then NFKC again so the folded form is itself normalized."""
    return unicodedata.normalize("NFKC", surface.casefold())


def stem(exact: str) -> str:
    """Stem only alphabetic tokens of 4+ letters that are not protected."""
    if len(exact) < MIN_STEM_LENGTH or not exact.isalpha() or exact in PROTECTED_WORDS:
        return exact
    return _stem_word(exact)


@dataclass(frozen=True)
class _Atom:
    start: int  # normalized coordinates
    end: int
    exact: str


class TextAnalyzer:
    """Implements the Analyzer protocol. Stateless and safe to share across threads."""

    version: str = ANALYZER_VERSION

    def analyze(self, text: str) -> list[Token]:
        if not text or text.isspace():
            return []
        norm = normalize(text)
        source = norm.text
        rules = _MARK_RULES if not source.isascii() and _HAS_MARK.search(source) else _PLAIN_RULES
        tokens: list[Token] = []
        position = 0
        index = 0
        while True:
            match = rules.master.search(source, index)
            if match is None:
                break
            kind = match.lastgroup
            if kind == "bigo":
                close = _big_o_end(source, match.end() - 1)
                if close is None:
                    # Unbalanced or not Big-O: "O" is an ordinary word.
                    atom_match = rules.atom.match(source, match.start())
                    assert atom_match is not None  # "O" always matches the word rule
                    atom = _atom(atom_match)
                    tokens.append(_token(norm, atom, stem(atom.exact), position))
                    position += 1
                    index = atom_match.end()
                    continue
                parts = [_Atom(match.start(), match.start() + 1, "o")]
                parts.extend(_atoms(rules, source, match.end(), close - 1))
                canonical = fold(_WHITESPACE.sub("", source[match.start() : close]))
                position = _emit_compound(
                    norm, tokens, match.start(), close, canonical, parts, position
                )
                index = _skip_possessive(rules, source, close)
            elif kind == "slash":
                parts = _slash_parts(match)
                canonical = fold(match.group())
                position = _emit_compound(
                    norm, tokens, match.start(), match.end(), canonical, parts, position
                )
                index = _skip_possessive(rules, source, match.end())
            else:
                atom = _atom(match)
                tokens.append(_token(norm, atom, stem(atom.exact), position))
                position += 1
                index = match.end()
                if kind != "word":
                    index = _skip_possessive(rules, source, index)
        return tokens


def _atom(match: re.Match[str]) -> _Atom:
    start, end = match.span()
    surface = match.group()
    if match.lastgroup == "word" and len(surface) > 2 and surface[-2:] in ("'s", "'S"):
        end -= 2  # drop the possessive: Dijkstra's -> dijkstra
        surface = surface[:-2]
    return _Atom(start, end, fold(surface))


def _skip_possessive(rules: _Rules, source: str, index: int) -> int:
    """Skip a possessive 's after a non-word token: TCP/IP's, C++'s, x_i's."""
    if source[index : index + 2] in ("'s", "'S"):
        after = index + 2
        if after == len(source) or not rules.alnum.match(source, after):
            return after
    return index


def _atoms(rules: _Rules, source: str, start: int, end: int) -> list[_Atom]:
    atoms: list[_Atom] = []
    index = start
    while True:
        match = rules.atom.search(source, index, end)
        if match is None:
            return atoms
        atoms.append(_atom(match))
        index = match.end()


def _slash_parts(match: re.Match[str]) -> list[_Atom]:
    parts: list[_Atom] = []
    offset = match.start()
    for piece in match.group().split("/"):
        parts.append(_Atom(offset, offset + len(piece), fold(piece)))
        offset += len(piece) + 1
    return parts


def _big_o_end(source: str, open_index: int) -> int | None:
    """Index just past the ')' that balances source[open_index], or None.

    Looks at most MAX_BIG_O_CONTENT characters ahead, so a stray "O(" costs
    constant work and scanning stays linear.
    """
    depth = 0
    has_content = False
    limit = min(len(source), open_index + MAX_BIG_O_CONTENT + 2)
    for i in range(open_index, limit):
        ch = source[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1 if has_content else None
        elif ch.isalnum():
            has_content = True
        elif ch not in _BIG_O_SYMBOLS and not unicodedata.combining(ch):
            return None
    return None


def _emit_compound(
    norm: Normalized,
    tokens: list[Token],
    start: int,
    end: int,
    canonical: str,
    parts: list[_Atom],
    position: int,
) -> int:
    """Compound shares the first part's position; parts take consecutive positions."""
    original_start, original_end = norm.original_span(start, end)
    tokens.append(Token(canonical, canonical, position, original_start, original_end))
    for offset, part in enumerate(parts):
        tokens.append(_token(norm, part, stem(part.exact), position + offset))
    return position + len(parts)


def _token(norm: Normalized, atom: _Atom, stemmed: str, position: int) -> Token:
    original_start, original_end = norm.original_span(atom.start, atom.end)
    return Token(atom.exact, stemmed, position, original_start, original_end)
