import unicodedata

from slidefind.analysis.normalize import normalize


def test_ascii_text_without_changes_keeps_identity_mapping() -> None:
    result = normalize("plain ASCII text, no changes")

    assert result.text == "plain ASCII text, no changes"
    assert result.starts is None and result.ends is None
    assert result.original_span(6, 11) == (6, 11)


def test_normalized_text_equals_nfkc_plus_documented_steps() -> None:
    original = "\ufb01nd n\u00b2 \uff34\uff23\uff30 don\u2019t algo-\nrithm"
    result = normalize(original)

    assert result.text == "find n^2 TCP don't algorithm"
    assert len(result.starts or []) == len(result.text)
    assert len(result.ends or []) == len(result.text)


def test_every_character_maps_to_a_valid_source_span() -> None:
    originals = [
        "\ufb03 \u00bd \u2460 e\u0301 \u1100\u1161 x\u207b\u00b9",
        "a\u00a0b\u3000c\u00adsoft-\nhyphen",
        "\u0939\u093f\u0928\u094d\u0926\u0940 \u6771\u4eac",  # already NFKC: identity map
    ]
    for original in originals:
        result = normalize(original)
        spans = [result.original_span(i, i + 1) for i in range(len(result.text))]
        for start, end in spans:
            assert 0 <= start < end <= len(original)
        # Spans never go backwards.
        assert [s for s, _ in spans] == sorted(s for s, _ in spans)
        assert [e for _, e in spans] == sorted(e for _, e in spans)


def test_already_normalized_non_ascii_text_keeps_identity_mapping() -> None:
    text = "\u0939\u093f\u0928\u094d\u0926\u0940 \u6771\u4eac caf\u00e9"
    result = normalize(text)

    assert result.text == text
    assert result.starts is None


def test_ligature_characters_share_their_source_span() -> None:
    result = normalize("x\ufb01y")  # "ﬁ" becomes two characters

    assert result.text == "xfiy"
    assert result.original_span(1, 2) == (1, 2)  # "f"
    assert result.original_span(2, 3) == (1, 2)  # "i"
    assert result.original_span(0, 4) == (0, 3)


def test_hyphen_join_removes_characters_and_keeps_spans() -> None:
    original = "algo-\nrithm"
    result = normalize(original)

    assert result.text == "algorithm"
    assert result.original_span(0, len(result.text)) == (0, len(original))
    assert result.original_span(4, 5) == (6, 7)  # "r" after the removed "-\n"


def test_superscript_run_maps_to_one_caret() -> None:
    result = normalize("x\u00b9\u2070 y")

    assert result.text == "x^10 y"
    assert result.original_span(1, 4) == (1, 3)


def test_nfkc_is_applied_after_superscripts() -> None:
    original = "n\u00b2"
    assert unicodedata.normalize("NFKC", original) == "n2"  # what plain NFKC would do
    assert normalize(original).text == "n^2"
