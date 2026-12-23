from slidefind.analysis import TextAnalyzer
from slidefind.models import FieldName
from slidefind.search import (
    SNIPPET_WIDTH,
    Snippet,
    build_snippet,
    find_hits,
    make_snippet,
    parse_query,
)

ANALYZER = TextAnalyzer()
ELLIPSIS = "\u2026"


def snippet_for(text: str, query: str, field: FieldName = "body") -> Snippet:
    return build_snippet({field: text}, ANALYZER, parse_query(query, ANALYZER))


def highlighted(snippet: Snippet) -> list[str]:
    return [snippet.text[s:e] for s, e in snippet.highlights]


def assert_valid(snippet: Snippet) -> None:
    previous_end = -1
    for start, end in snippet.highlights:
        assert 0 <= start < end <= len(snippet.text)
        assert start > previous_end  # sorted, not overlapping, not touching
        previous_end = end


def test_short_text_is_returned_whole_with_exact_highlights() -> None:
    snippet = snippet_for("Dijkstra finds shortest paths.", "shortest dijkstra")
    assert snippet.text == "Dijkstra finds shortest paths."
    assert snippet.highlights == ((0, 8), (15, 23))
    assert highlighted(snippet) == ["Dijkstra", "shortest"]
    assert snippet.field == "body"
    assert_valid(snippet)


def test_stemmed_matches_are_highlighted_in_the_original_wording() -> None:
    snippet = snippet_for("Apples and more APPLES; an apple.", "apples")
    assert highlighted(snippet) == ["Apples", "APPLES", "apple"]


def test_long_text_with_a_match_far_from_the_start() -> None:
    text = "filler words here. " * 60 + "The needle is here." + " trailing text." * 40
    snippet = snippet_for(text, "needle")
    assert snippet.text.startswith(f"{ELLIPSIS} ") and snippet.text.endswith(f" {ELLIPSIS}")
    core = snippet.text[2:-2]
    assert core in text
    assert len(core) <= SNIPPET_WIDTH
    assert len(core) >= SNIPPET_WIDTH - 25  # about 200, trimmed to word boundaries
    assert highlighted(snippet) == ["needle"]
    assert_valid(snippet)


def test_window_with_the_most_distinct_terms_wins() -> None:
    text = (
        "graph " + "padding " * 40 + "graph graph graph " + "padding " * 40
        + "graph search algorithm together " + "padding " * 40
    )
    snippet = snippet_for(text, "graph search algorithm")
    assert {word.casefold() for word in highlighted(snippet)} >= {"graph", "search", "algorithm"}


def test_phrase_hits_come_first() -> None:
    text = (
        "search graph algorithm search graph algorithm " + "padding " * 50
        + "a graph search here " + "padding " * 50
    )
    snippet = snippet_for(text, '"graph search" algorithm')
    assert "graph search" in highlighted(snippet)  # the whole phrase is one highlight


def test_overlapping_compound_highlights_are_merged() -> None:
    snippet = snippet_for("Use TCP/IP stacks.", "tcp/ip tcp ip")
    assert highlighted(snippet) == ["TCP/IP"]
    assert_valid(snippet)


def test_unicode_offsets_are_code_points() -> None:
    text = "\U0001f600 Caf\u00e9 \u6771\u4eac \ufb01nd the M\u00fcller result"
    snippet = snippet_for(text, "find m\u00fcller \u6771\u4eac")
    assert highlighted(snippet) == ["\u6771\u4eac", "\ufb01nd", "M\u00fcller"]
    assert snippet.text == text  # the ligature stays as stored
    assert_valid(snippet)


def test_line_breaks_become_spaces_without_moving_offsets() -> None:
    snippet = snippet_for("first line\nsecond\tline with term", "term")
    assert snippet.text == "first line second line with term"
    assert highlighted(snippet) == ["term"]


def test_text_containing_markup_is_returned_as_is() -> None:
    snippet = snippet_for("<b>bold</b> & <script>x</script> term", "term")
    assert snippet.text == "<b>bold</b> & <script>x</script> term"
    assert highlighted(snippet) == ["term"]


def test_empty_fields_and_fields_without_matches() -> None:
    empty = build_snippet({}, ANALYZER, parse_query("term", ANALYZER))
    assert empty == Snippet("", (), None)
    no_match = build_snippet(
        {"title": "Title", "body": "nothing relevant here"},
        ANALYZER,
        parse_query("term", ANALYZER),
    )
    assert (no_match.text, no_match.highlights, no_match.field) == (
        "nothing relevant here",
        (),
        "body",
    )
    assert make_snippet("", [], "body") == Snippet("", (), "body")


def test_match_only_in_notes_uses_the_notes_field() -> None:
    snippet = build_snippet(
        {"title": "Slide", "body": "body text", "notes": "remember the priority queue"},
        ANALYZER,
        parse_query('"priority queue"', ANALYZER),
    )
    assert snippet.field == "notes"
    assert highlighted(snippet) == ["priority queue"]


def test_doc_title_is_never_used_for_snippets() -> None:
    snippet = build_snippet(
        {"doc_title": "Graph Theory", "body": "intro"},
        ANALYZER,
        parse_query("graph", ANALYZER),
    )
    assert (snippet.text, snippet.highlights, snippet.field) == ("intro", (), "body")


def test_find_hits_reports_phrase_spans() -> None:
    query = parse_query('"O(n log n)" sort', ANALYZER)
    hits = find_hits("sort in O(n log n) time", ANALYZER, query.highlight_terms, query.phrases)
    phrase_hits = [(h.start, h.end) for h in hits if h.is_phrase]
    assert phrase_hits == [(8, 18)]
    assert "sort" in {h.key[2:] for h in hits if not h.is_phrase}


def test_many_shapes_produce_valid_ranges() -> None:
    words = ["graph", "search", "x_i", "C++", "Dijkstra's", "TCP/IP", "\u00e9t\u00e9"]
    for repeat in (1, 3, 25):
        for gap in (" ", ", ", " pad " * 10):
            text = gap.join(words * repeat)
            snippet = snippet_for(text, " ".join(words))
            assert_valid(snippet)
            assert snippet.highlights
    # Words glued together form one token: nothing to highlight, still valid.
    glued = snippet_for("".join(words), " ".join(words))
    assert_valid(glued)
    assert glued.highlights == ()
