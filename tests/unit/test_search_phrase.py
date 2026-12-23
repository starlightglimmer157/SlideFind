from slidefind.analysis import TextAnalyzer
from slidefind.models import Posting
from slidefind.search import matching_units, phrase_starts, term_offsets

ANALYZER = TextAnalyzer()


def tokens(text: str):  # type: ignore[no-untyped-def]
    return ANALYZER.analyze(text)


def test_term_offsets_use_the_requested_space() -> None:
    assert term_offsets(tokens("shortest paths"), "exact") == [("shortest", 0), ("paths", 1)]
    assert term_offsets(tokens("shortest paths"), "stem") == [("shortest", 0), ("path", 1)]
    assert term_offsets(tokens("tcp/ip stack")) == [
        ("tcp/ip", 0),
        ("tcp", 0),
        ("ip", 1),
        ("stack", 2),
    ]
    assert term_offsets([]) == []


def test_phrase_starts() -> None:
    offsets = [("graph", 0), ("search", 1)]
    assert phrase_starts(offsets, {"graph": {0, 5}, "search": {1, 9}}) == {0}  # consecutive
    assert phrase_starts(offsets, {"graph": {0}, "search": {2}}) == set()  # gap
    assert phrase_starts(offsets, {"graph": {3}, "search": {2}}) == set()  # wrong order
    assert phrase_starts(offsets, {"graph": {0}}) == set()  # missing term
    assert phrase_starts([], {"graph": {0}}) == set()


def test_repeated_words_in_a_phrase() -> None:
    offsets = [("the", 0), ("the", 1)]
    assert phrase_starts(offsets, {"the": {4}}) == set()
    assert phrase_starts(offsets, {"the": {4, 5, 6}}) == {4, 5}
    three = [("to", 0), ("be", 1), ("to", 4), ("be", 5)]
    assert phrase_starts(three, {"to": {0, 4}, "be": {1, 5}}) == {0}


def test_compound_positions_must_all_be_present() -> None:
    offsets = term_offsets(tokens("tcp/ip stack"))
    full = {"tcp/ip": {7}, "tcp": {7}, "ip": {8}, "stack": {9}}
    assert phrase_starts(offsets, full) == {7}
    without_compound = {"tcp": {7}, "ip": {8}, "stack": {9}}  # text was "TCP IP stack"
    assert phrase_starts(offsets, without_compound) == set()


def test_matching_units_requires_one_unit_and_one_field() -> None:
    phrase = tokens("machine learning")
    postings = {
        "machine": [
            Posting(1, "title", (0,)),  # unit 1: words in different fields
            Posting(2, "body", (3,)),  # unit 2: consecutive in body
            Posting(3, "body", (0,)),  # unit 3: same field, not adjacent
            Posting(4, "notes", (1,)),  # unit 4: in notes and in title
            Posting(4, "title", (0,)),
        ],
        "learning": [
            Posting(1, "body", (1,)),
            Posting(2, "body", (4,)),
            Posting(3, "body", (5,)),
            Posting(4, "notes", (2,)),
            Posting(4, "title", (1,)),
            Posting(5, "body", (1,)),  # unit 5: "machine" absent
        ],
    }
    assert matching_units(phrase, postings) == {
        2: frozenset({"body"}),
        4: frozenset({"notes", "title"}),
    }
    assert matching_units(phrase, {}) == {}
    assert matching_units([], postings) == {}


def test_search_package_runs_no_sql_and_does_no_tokenizing_of_its_own() -> None:
    import ast
    from pathlib import Path

    import slidefind.search as search_package

    package = Path(search_package.__file__).parent
    for source in sorted(package.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            for name in names:
                root = name.split(".")[0]
                assert root not in {"sqlite3", "snowballstemmer", "unicodedata", "re"}, (
                    source.name,
                    name,
                )
                assert not name.startswith(("slidefind.indexing", "slidefind.api")), (
                    source.name,
                    name,
                )


def test_matching_units_in_stem_space() -> None:
    phrase = tokens("running apples")
    postings = {"run": [Posting(1, "body", (2,))], "appl": [Posting(1, "body", (3,))]}
    assert matching_units(phrase, postings, "stem") == {1: frozenset({"body"})}
    assert matching_units(phrase, postings, "exact") == {}
