import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import slidefind.analysis.analyzer as analyzer_module
from slidefind.analysis import (
    ANALYZER_VERSION,
    PROTECTED_SYMBOL_TERMS,
    PROTECTED_WORDS,
    STOPWORDS,
    TextAnalyzer,
)
from slidefind.models import Analyzer, Token

ANALYZER = TextAnalyzer()
ANALYSIS_DIR = Path(analyzer_module.__file__).parent


def exact_positions(text: str) -> list[tuple[str, int]]:
    return [(token.exact, token.position) for token in ANALYZER.analyze(text)]


def exacts(text: str) -> list[str]:
    return [token.exact for token in ANALYZER.analyze(text)]


def spans(text: str) -> list[str]:
    return [text[token.start : token.end] for token in ANALYZER.analyze(text)]


# Every row of the "Text analysis" table in docs/SPEC.md, with positions.
SPEC_ROWS = [
    ("C++, C#", [("c++", 0), ("c#", 1)]),
    ("A*", [("a*", 0)]),
    ("O(n log n)", [("o(nlogn)", 0), ("o", 0), ("n", 1), ("log", 2), ("n", 3)]),
    ("TCP/IP", [("tcp/ip", 0), ("tcp", 0), ("ip", 1)]),
    ("x_i, 3.14", [("x_i", 0), ("3.14", 1)]),
    ("Dijkstra's", [("dijkstra", 0)]),
]


@pytest.mark.parametrize(("text", "expected"), SPEC_ROWS)
def test_spec_table_rows(text: str, expected: list[tuple[str, int]]) -> None:
    assert exact_positions(text) == expected


def test_later_words_continue_after_the_last_compound_part() -> None:
    assert exact_positions("use O(n log n) sorting over TCP/IP today") == [
        ("use", 0),
        ("o(nlogn)", 1),
        ("o", 1),
        ("n", 2),
        ("log", 3),
        ("n", 4),
        ("sorting", 5),
        ("over", 6),
        ("tcp/ip", 7),
        ("tcp", 7),
        ("ip", 8),
        ("today", 9),
    ]


EDGE_CASES = [
    # A* only for a standalone capital followed by *.
    ("a*b", [("a", 0), ("b", 1)]),
    ("A*b", [("a", 0), ("b", 1)]),
    ("A* search", [("a*", 0), ("search", 1)]),
    ("using A*.", [("using", 0), ("a*", 1)]),
    ("(A*)", [("a*", 0)]),
    ("IDA*", [("ida", 0)]),
    ("**A**", [("a", 0)]),
    ("a* search", [("a", 0), ("search", 1)]),  # lowercase is not A*: see decision doc
    # Protected symbol terms, case-insensitive.
    ("c++ and C++ and F#", [("c++", 0), ("and", 1), ("c++", 2), ("and", 3), ("f#", 4)]),
    ("C++'s", [("c++", 0)]),
    ("C+", [("c", 0)]),
    # Big-O: case-insensitive, nested, unbalanced, bounded.
    ("o(n log n)", [("o(nlogn)", 0), ("o", 0), ("n", 1), ("log", 2), ("n", 3)]),
    ("O(n log(n))", [("o(nlog(n))", 0), ("o", 0), ("n", 1), ("log", 2), ("n", 3)]),
    ("O(1)", [("o(1)", 0), ("o", 0), ("1", 1)]),
    ("O(E log V)", [("o(elogv)", 0), ("o", 0), ("e", 1), ("log", 2), ("v", 3)]),
    ("O(|V| + |E|)", [("o(|v|+|e|)", 0), ("o", 0), ("v", 1), ("e", 2)]),
    ("O(n^2)", [("o(n^2)", 0), ("o", 0), ("n^2", 1)]),
    ("O(", [("o", 0)]),
    ("O( unbalanced", [("o", 0), ("unbalanced", 1)]),
    ("O(n", [("o", 0), ("n", 1)]),
    ("O(n log(n)", [("o", 0), ("n", 1), ("log", 2), ("n", 3)]),
    ("O()", [("o", 0)]),
    ("O(n))", [("o(n)", 0), ("o", 0), ("n", 1)]),
    ("O(n\nlog n)", [("o", 0), ("n", 1), ("log", 2), ("n", 3)]),
    ("BigO(n)", [("bigo", 0), ("n", 1)]),
    ("O(n = m)", [("o", 0), ("n", 1), ("m", 2)]),
    # Slash compounds.
    ("tcp/ip", [("tcp/ip", 0), ("tcp", 0), ("ip", 1)]),
    ("input/output", [("input/output", 0), ("input", 0), ("output", 1)]),
    ("a/b/c", [("a/b/c", 0), ("a", 0), ("b", 1), ("c", 2)]),
    ("TCP/IP's", [("tcp/ip", 0), ("tcp", 0), ("ip", 1)]),
    ("/usr", [("usr", 0)]),
    # Keep whole.
    ("snake_case_name", [("snake_case_name", 0)]),
    ("x_i's", [("x_i", 0)]),
    ("192.168.0.1", [("192.168.0.1", 0)]),
    ("version 3.11.", [("version", 0), ("3.11", 1)]),
    ("x^-1 2^n", [("x^-1", 0), ("2^n", 1)]),
    # Possessives and apostrophes.
    ("Dijkstra\u2019s", [("dijkstra", 0)]),
    ("DIJKSTRA'S", [("dijkstra", 0)]),
    ("students' work", [("students", 0), ("work", 1)]),
    ("don't O'Brien", [("don't", 0), ("o'brien", 1)]),
    ("don\u2019t", [("don't", 0)]),
    ("'s", [("s", 0)]),
    # Separators.
    ("breadth-first", [("breadth", 0), ("first", 1)]),
    ("Algorithm\tComplexity", [("algorithm", 0), ("complexity", 1)]),
    ("a\u00a0b\u3000c", [("a", 0), ("b", 1), ("c", 2)]),
    # Superscripts.
    ("n\u00b2", [("n^2", 0)]),
    ("x\u207b\u00b9", [("x^-1", 0)]),
    ("2\u207f", [("2^n", 0)]),
    ("O(n\u00b2)", [("o(n^2)", 0), ("o", 0), ("n^2", 1)]),
]


@pytest.mark.parametrize(("text", "expected"), EDGE_CASES)
def test_edge_cases(text: str, expected: list[tuple[str, int]]) -> None:
    assert exact_positions(text) == expected


@pytest.mark.parametrize("text", ["", " ", "\n\t  \r\n", "!!! ... ,, -- ** ()", "\u00ad"])
def test_empty_whitespace_and_punctuation_give_no_tokens(text: str) -> None:
    assert ANALYZER.analyze(text) == []


def test_repeated_terms_each_take_a_position() -> None:
    assert exact_positions("the the the") == [("the", 0), ("the", 1), ("the", 2)]
    assert exact_positions("graph Graph GRAPH") == [("graph", 0), ("graph", 1), ("graph", 2)]


def test_stopwords_are_exported_and_never_dropped() -> None:
    assert isinstance(STOPWORDS, frozenset)
    assert {"the", "a", "of", "and", "to"} <= STOPWORDS
    assert all(word == word.casefold() for word in STOPWORDS)
    text = " ".join(sorted(STOPWORDS))
    assert exacts(text) == sorted(STOPWORDS)
    assert exact_positions("the A* of it") == [("the", 0), ("a*", 1), ("of", 2), ("it", 3)]


# --- Stemming ---------------------------------------------------------------


STEMS = [
    ("algorithms", "algorithm"),
    ("searching", "search"),
    ("graphs", "graph"),
    ("runs", "run"),  # exactly four letters: stemmed
    ("fly", "fly"),  # three letters: never stemmed (Snowball alone gives "fli")
    ("its", "its"),  # Snowball alone gives "it"
    ("is", "is"),
    ("bayes", "bayes"),  # protected (Snowball gives "bay")
    ("dbms", "dbms"),
    ("pandas", "pandas"),
    ("windows", "windows"),
    ("ipv4", "ipv4"),  # not alphabetic
    ("don't", "don't"),
    ("c++", "c++"),
    ("A*", "a*"),
    ("3.14", "3.14"),
    ("x_i", "x_i"),
    ("dijkstra", "dijkstra"),
]


@pytest.mark.parametrize(("word", "expected"), STEMS)
def test_stemming_rules(word: str, expected: str) -> None:
    tokens = ANALYZER.analyze(word)
    assert len(tokens) == 1
    assert tokens[0].stem == expected


def test_stemming_never_depends_on_letter_case() -> None:
    for word in ("SEARCHING", "Searching", "searching", "BAYES", "Bayes", "DBMS"):
        lower = ANALYZER.analyze(word.lower())[0]
        token = ANALYZER.analyze(word)[0]
        assert (token.exact, token.stem) == (lower.exact, lower.stem), word


def test_compound_stem_equals_exact_and_parts_are_stemmed() -> None:
    tokens = ANALYZER.analyze("inputs/outputs")
    assert [(t.exact, t.stem) for t in tokens] == [
        ("inputs/outputs", "inputs/outputs"),
        ("inputs", "input"),
        ("outputs", "output"),
    ]
    big_o = ANALYZER.analyze("O(n log n)")[0]
    assert big_o.stem == big_o.exact == "o(nlogn)"


def test_protected_lists_are_consistent() -> None:
    assert all(len(word) >= 3 and word.isalpha() for word in PROTECTED_WORDS)
    for term in PROTECTED_SYMBOL_TERMS:
        assert exacts(term.upper()) == [term]


# --- Offsets ----------------------------------------------------------------


OFFSET_CORPUS = [
    "Dijkstra's algorithm finds O(E log V) shortest paths.",
    "TCP/IP, C++, C# and A* search; x_i = 3.14.",
    "\ufb01nd the \ufb02ow \ufb03ce",  # ligatures fi, fl, ffi
    "Stra\u00dfe GR\u00d6SSE \u0130stanbul",  # casefold changes length
    "\uff34\uff23\uff30\uff0f\uff29\uff30 \uff11\uff12\uff13",  # fullwidth
    "algo-\nrithm and well-\n  known and TCP-\nIP",
    "e\u0301cole re\u0301sume\u0301",  # decomposed accents
    "n\u00b2 + m\u00b3 = O(n\u00b2)",
    "\u00bd cup, \u2460 item, word\u2122",
    "\u1100\u1161 \u1102\u1161",  # Hangul jamo that compose
    "\u0939\u093f\u0928\u094d\u0926\u0940 \u092d\u093e\u0937\u093e",  # Devanagari
    "\u041f\u0440\u0438\u0432\u0435\u0442 \u043c\u0438\u0440 \u6771\u4eac\u5927\u5b66",
    "Dijkstra\u2019s and students\u2019 and don\u2019t",
    "soft\u00adhyphen and line\u00ad\nbreak",
]


@pytest.mark.parametrize("text", OFFSET_CORPUS)
def test_offsets_slice_back_to_the_source_span(text: str) -> None:
    tokens = ANALYZER.analyze(text)
    assert tokens
    for token in tokens:
        assert 0 <= token.start < token.end <= len(text)
        source_span = text[token.start : token.end]
        # Re-analyzing the original span yields the same term.
        assert token.exact in {t.exact for t in ANALYZER.analyze(source_span)}, (
            token,
            source_span,
        )


def test_positions_are_contiguous_from_zero() -> None:
    for text in OFFSET_CORPUS:
        positions = {token.position for token in ANALYZER.analyze(text)}
        assert positions == set(range(len(positions))), text


def test_ascii_token_spans_are_exact_slices() -> None:
    text = "Graph SEARCH, x_i and 3.14 in C# code"
    for token in ANALYZER.analyze(text):
        assert text[token.start : token.end].casefold() == token.exact


def test_offsets_when_normalization_changes_length() -> None:
    text = "\ufb01nd Stra\u00dfe \uff34\uff23\uff30\uff0f\uff29\uff30 end"
    tokens = ANALYZER.analyze(text)

    assert [(t.exact, text[t.start : t.end]) for t in tokens] == [
        ("find", "\ufb01nd"),  # 3 source chars, 4 normalized
        ("strasse", "Stra\u00dfe"),  # casefold makes it longer
        ("tcp/ip", "\uff34\uff23\uff30\uff0f\uff29\uff30"),
        ("tcp", "\uff34\uff23\uff30"),
        ("ip", "\uff29\uff30"),
        ("end", "end"),
    ]


def test_possessive_is_excluded_from_the_span() -> None:
    assert spans("see Dijkstra's paper") == ["see", "Dijkstra", "paper"]


def test_big_o_parts_have_their_own_spans() -> None:
    text = "is O(n log n) fast"
    assert spans(text) == ["is", "O(n log n)", "O", "n", "log", "n", "fast"]


def test_superscript_offsets_cover_the_superscript() -> None:
    tokens = ANALYZER.analyze("n\u00b2 x\u207b\u00b9")
    assert [(t.exact, t.start, t.end) for t in tokens] == [("n^2", 0, 2), ("x^-1", 3, 6)]


def test_hangul_composition_falls_back_to_word_level_offsets() -> None:
    tokens = ANALYZER.analyze("\u1100\u1161 test")
    assert [(t.exact, t.start, t.end) for t in tokens] == [("\uac00", 0, 2), ("test", 3, 7)]


# --- Hyphenated line breaks -------------------------------------------------


HYPHENATION = [
    ("algo-\nrithm", [("algorithm", "algo-\nrithm")]),
    ("algo-\r\nrithm", [("algorithm", "algo-\r\nrithm")]),
    ("algo- \n  rithm", [("algorithm", "algo- \n  rithm")]),
    ("algo\u2010\nrithm", [("algorithm", "algo\u2010\nrithm")]),
    ("algo\u2011\nrithm", [("algorithm", "algo\u2011\nrithm")]),  # NFKC: U+2011 -> U+2010
    ("algo\u00ad\nrithm", [("algorithm", "algo\u00ad\nrithm")]),
    ("algo\u00adrithm", [("algorithm", "algo\u00adrithm")]),
    # Not joined: the next line starts with a capital, a digit, or there is no break.
    ("TCP-\nIP", [("tcp", "TCP"), ("ip", "IP")]),
    ("page 3-\n4", [("page", "page"), ("3", "3"), ("4", "4")]),
    ("x-\n\nnext", [("x", "x"), ("next", "next")]),
    ("well-known", [("well", "well"), ("known", "known")]),
]


@pytest.mark.parametrize(("text", "expected"), HYPHENATION)
def test_hyphenated_line_breaks(text: str, expected: list[tuple[str, str]]) -> None:
    assert [(t.exact, text[t.start : t.end]) for t in ANALYZER.analyze(text)] == expected


# --- Unicode and non-English text -------------------------------------------


UNICODE_CASES = [
    ("\ufb01nd \ufb02ow", ["find", "flow"]),
    ("\uff34\uff23\uff30\uff0f\uff29\uff30", ["tcp/ip", "tcp", "ip"]),
    ("\u2460 \u00bd", ["1", "1", "2"]),
    ("Stra\u00dfe M\u00fcller na\u00efve", ["strasse", "m\u00fcller", "na\u00efve"]),
    ("e\u0301cole", ["\u00e9cole"]),  # composed by NFKC
    (
        "\u041f\u0440\u0438\u0432\u0435\u0442 \u041c\u0438\u0440",
        ["\u043f\u0440\u0438\u0432\u0435\u0442", "\u043c\u0438\u0440"],
    ),
    # Casefold keeps accents and turns final sigma into sigma.
    (
        "\u0391\u03bb\u03b3\u03cc\u03c1\u03b9\u03b8\u03bc\u03bf\u03c2",
        ["\u03b1\u03bb\u03b3\u03cc\u03c1\u03b9\u03b8\u03bc\u03bf\u03c3"],
    ),
    ("\u6771\u4eac\u5927\u5b66", ["\u6771\u4eac\u5927\u5b66"]),  # no CJK segmentation
    # Combining marks stay inside the word.
    ("\u0939\u093f\u0928\u094d\u0926\u0940", ["\u0939\u093f\u0928\u094d\u0926\u0940"]),
    ("\u0645\u0631\u062d\u0628\u0627", ["\u0645\u0631\u062d\u0628\u0627"]),
]


@pytest.mark.parametrize(("text", "expected"), UNICODE_CASES)
def test_unicode_and_non_english(text: str, expected: list[str]) -> None:
    assert exacts(text) == expected


def test_mixed_case_folds_identically() -> None:
    assert exacts("TCP/IP") == exacts("tcp/ip") == exacts("Tcp/Ip")
    assert exacts("O(N LOG N)") == exacts("o(n log n)")
    assert exacts("C# c#") == ["c#", "c#"]


# --- Determinism, contract, performance, boundaries ---------------------------


def test_same_input_gives_same_output() -> None:
    text = " ".join(OFFSET_CORPUS)
    first = ANALYZER.analyze(text)
    assert TextAnalyzer().analyze(text) == first
    assert ANALYZER.analyze(text) == first


def test_concurrent_use_is_consistent() -> None:
    texts = OFFSET_CORPUS * 8
    expected = [ANALYZER.analyze(text) for text in texts]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(ANALYZER.analyze, texts))
    assert results == expected


def test_satisfies_the_analyzer_protocol() -> None:
    def accepts(analyzer: Analyzer) -> Analyzer:
        return analyzer

    analyzer = accepts(TextAnalyzer())
    tokens = analyzer.analyze("Graph search")
    assert all(isinstance(token, Token) for token in tokens)
    assert analyzer.version == ANALYZER_VERSION


def test_version_names_rules_stemmer_and_unicode() -> None:
    rules, stemmer, unicode = ANALYZER_VERSION.split("/")
    assert rules == f"analyzer-{analyzer_module.RULES_VERSION}"
    assert stemmer.startswith("snowball-english-") and not stemmer.endswith("unknown")
    assert unicode.startswith("unicode-")


@pytest.mark.parametrize(
    ("text", "token_count"),
    [
        ("O(" * 50_000, 50_000),  # every "O(" is unbalanced
        ("O(n " * 25_000, 50_000),
        ("a/" * 50_000, 50_001),  # one slash compound with 50,000 parts
        ("x" * 200_000, 1),
        ("C+" * 50_000, 50_000),
        ("word " * 50_000, 50_000),
    ],
)
def test_adversarial_inputs_complete(text: str, token_count: int) -> None:
    assert len(ANALYZER.analyze(text)) == token_count


def test_long_big_o_content_is_not_a_compound() -> None:
    inner = "n " * (analyzer_module.MAX_BIG_O_CONTENT // 2 + 1)
    tokens = exacts(f"O({inner})")
    assert tokens[0] == "o"
    assert not any(token.startswith("o(") for token in tokens)


def test_analysis_package_does_not_depend_on_files_storage_or_ranking() -> None:
    forbidden_roots = {"sqlite3", "pypdfium2", "pptx", "fastapi", "uvicorn", "pathlib", "os"}
    forbidden_internal = {
        "slidefind.parsing",
        "slidefind.index",
        "slidefind.ranking",
        "slidefind.indexing",
        "slidefind.search",
        "slidefind.api",
        "slidefind.web",
    }
    for source in sorted(ANALYSIS_DIR.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            for name in names:
                assert name.split(".")[0] not in forbidden_roots, (source.name, name)
                assert not any(
                    name == bad or name.startswith(bad + ".") for bad in forbidden_internal
                ), (source.name, name)
