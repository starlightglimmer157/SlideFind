import pytest

from slidefind.analysis import TextAnalyzer
from slidefind.search import (
    MAX_QUERY_LENGTH,
    QueryTooLongError,
    SearchError,
    parse_query,
    split_quotes,
)

ANALYZER = TextAnalyzer()


def parse(text: str):  # type: ignore[no-untyped-def]
    return parse_query(text, ANALYZER)


def test_single_and_multiple_bare_terms() -> None:
    one = parse("graph")
    assert ([t.stem for t in one.bare_terms], one.phrases, one.scoring_terms) == (
        ["graph"],
        (),
        ("graph",),
    )
    many = parse("graph search Algorithms")
    assert [t.exact for t in many.bare_terms] == ["graph", "search", "algorithms"]
    assert many.scoring_terms == ("graph", "search", "algorithm")


def test_bare_terms_carry_exact_stem_and_source_text() -> None:
    query = parse("Running APPLES")
    assert [(t.exact, t.stem, t.text) for t in query.bare_terms] == [
        ("running", "run", "Running"),
        ("apples", "appl", "APPLES"),
    ]
    assert query.scoring_terms == ("run", "appl")  # stem space: never the raw words


def test_one_phrase() -> None:
    query = parse('"shortest paths"')
    assert len(query.phrases) == 1
    phrase = query.phrases[0]
    assert phrase.text == "shortest paths"
    assert phrase.exact_terms == ("shortest", "paths")  # exact space for matching
    assert [t.position for t in phrase.tokens] == [0, 1]
    assert query.bare_terms == ()
    assert query.scoring_terms == ("shortest", "path")  # phrase words score as stems


def test_multiple_phrases_and_bare_terms() -> None:
    query = parse('dijkstra "shortest paths" heap "priority queue"')
    assert [p.text for p in query.phrases] == ["shortest paths", "priority queue"]
    assert [t.exact for t in query.bare_terms] == ["dijkstra", "heap"]
    assert query.scoring_terms == ("dijkstra", "shortest", "path", "heap", "prioriti", "queue")


@pytest.mark.parametrize(
    ("text", "phrases", "bare"),
    [
        ('graph "search', [], ["graph", "search"]),  # unmatched: plain text
        ('"graph" search "', ["graph"], ["search"]),  # trailing quote ignored
        ('"a b" "c', ["a b"], ["c"]),
        ("\u201cshortest path\u201d", ["shortest path"], []),  # curly quotes
        ('say "" nothing', [], ["say", "nothing"]),  # empty phrase ignored
        ('"!!!" graph', [], ["graph"]),  # phrase with no tokens ignored
    ],
)
def test_quote_handling(text: str, phrases: list[str], bare: list[str]) -> None:
    query = parse(text)
    assert [p.text for p in query.phrases] == phrases
    assert [t.exact for t in query.bare_terms] == bare


def test_split_quotes() -> None:
    assert split_quotes('a "b c" d') == [(False, "a "), (True, "b c"), (False, " d")]
    assert split_quotes('a "b') == [(False, "a "), (False, "b")]
    assert split_quotes('"x"') == [(True, "x")]


@pytest.mark.parametrize("text", ["", "   ", "!!! ... ---", '""', '" "', "\u201c\u201d"])
def test_queries_with_no_usable_tokens_are_empty(text: str) -> None:
    query = parse(text)
    assert query.is_empty
    assert query.scoring_terms == ()


def test_length_limit() -> None:
    assert not parse("a" * MAX_QUERY_LENGTH).is_empty
    with pytest.raises(QueryTooLongError, match="501 characters long; the limit is 500"):
        parse("a" * (MAX_QUERY_LENGTH + 1))
    assert issubclass(QueryTooLongError, ValueError)
    assert issubclass(QueryTooLongError, SearchError)


def test_repeated_terms_count_once() -> None:
    query = parse("graph Graph GRAPH graphs")
    assert [t.stem for t in query.bare_terms] == ["graph"]
    assert query.scoring_terms == ("graph",)
    phrase_and_bare = parse('graph "graph search"')
    assert phrase_and_bare.scoring_terms == ("graph", "search")


def test_stop_words_are_dropped_from_bare_terms_unless_nothing_else_remains() -> None:
    with_content = parse("the graph of trees")
    assert [t.exact for t in with_content.bare_terms] == ["graph", "trees"]
    assert with_content.dropped_stopwords == ("the", "of")

    only_stopwords = parse("the of")
    assert [t.exact for t in only_stopwords.bare_terms] == ["the", "of"]
    assert only_stopwords.dropped_stopwords == ()

    with_phrase = parse('"to be or not to be" the')
    assert with_phrase.bare_terms == ()
    assert with_phrase.dropped_stopwords == ("the",)
    # Phrase words always score, stop words included; they are highlighted as
    # part of the phrase, not one by one.
    assert with_phrase.scoring_terms == ("to", "be", "or", "not")
    assert with_phrase.highlight_terms == ()


def test_compound_tokens_keep_the_analyzer_positions() -> None:
    query = parse('TCP/IP "tcp/ip stack"')
    assert [t.stem for t in query.bare_terms] == ["tcp/ip", "tcp", "ip"]
    phrase = query.phrases[0]
    assert [(t.exact, t.position) for t in phrase.tokens] == [
        ("tcp/ip", 0),
        ("tcp", 0),
        ("ip", 1),
        ("stack", 2),
    ]


def test_technical_queries_from_the_spec() -> None:
    assert [t.exact for t in parse("C++ C#").bare_terms] == ["c++", "c#"]
    assert [t.exact for t in parse("A*").bare_terms] == ["a*"]
    assert parse('"O(n log n)"').phrases[0].exact_terms == ("o(nlogn)", "o", "n", "log")
    assert [t.exact for t in parse("x_i 3.14").bare_terms] == ["x_i", "3.14"]
    assert [t.exact for t in parse("Dijkstra's").bare_terms] == ["dijkstra"]
