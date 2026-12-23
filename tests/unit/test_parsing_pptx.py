from pathlib import Path
from types import SimpleNamespace

import pytest
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.presentation import Presentation as PresentationType
from pptx.util import Inches

import slidefind.parsing.pptx as pptx_module
from slidefind.models import FieldName, ParsedDocument, ParseError
from slidefind.parsing import PptxParser
from slidefind.parsing.pptx import MAX_GROUP_DEPTH, _is_boilerplate
from tests.fixtures.builders import (
    add_blank_slide,
    add_content_slide,
    add_table,
    add_text_box,
    corrupt_zip_copy,
    new_presentation,
    save,
    zip_without_presentation,
)

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures"


def field_values(doc: ParsedDocument, field: FieldName) -> list[str]:
    return [unit.fields[field] for unit in doc.units]


def test_sample_pptx_fixture_exact_content() -> None:
    doc = PptxParser().parse(FIXTURE_DIR / "sample.pptx")

    assert doc.file_type == "pptx"
    assert doc.title == "SlideFind PPTX Fixture"
    assert doc.warnings == []
    assert [unit.number for unit in doc.units] == [1, 2]
    assert [unit.kind for unit in doc.units] == ["slide", "slide"]
    assert dict(doc.units[0].fields) == {
        "doc_title": "SlideFind PPTX Fixture",
        "title": "Graph Search",
        "body": (
            "Breadth-first search explores one level at a time.\n"
            "Algorithm\tComplexity\n"
            "Dijkstra\tO(E log V)"
        ),
        "notes": "Speaker note: compare the priority queue implementations.",
    }
    assert dict(doc.units[1].fields) == {
        "doc_title": "SlideFind PPTX Fixture",
        "title": "",
        "body": "This slide deliberately has no title placeholder.",
        "notes": "",
    }


def test_sample_pptx_metadata() -> None:
    doc = PptxParser().parse(FIXTURE_DIR / "sample.pptx")

    assert doc.metadata["title"] == "SlideFind PPTX Fixture"
    assert "created" in doc.metadata
    assert all(value for value in doc.metadata.values())


def test_slides_keep_order_numbers_and_boundaries(tmp_path: Path) -> None:
    presentation = new_presentation(title="Three Slides", author="Grace")
    add_content_slide(presentation, "First", "alpha body", notes="alpha notes")
    add_content_slide(presentation, "Second", "beta body")
    add_content_slide(presentation, "Third", "gamma body", notes="gamma notes")
    path = save(presentation, tmp_path / "three.pptx")

    doc = PptxParser().parse(path)

    assert [unit.number for unit in doc.units] == [1, 2, 3]
    assert {unit.kind for unit in doc.units} == {"slide"}
    assert field_values(doc, "title") == ["First", "Second", "Third"]
    assert field_values(doc, "body") == ["alpha body", "beta body", "gamma body"]
    assert field_values(doc, "notes") == ["alpha notes", "", "gamma notes"]
    assert field_values(doc, "doc_title") == ["Three Slides"] * 3
    assert doc.metadata["author"] == "Grace"


def test_slide_order_follows_presentation_not_file_names(tmp_path: Path) -> None:
    presentation = new_presentation()
    for label in ("one", "two", "three"):
        add_content_slide(presentation, label, f"{label} body")
    slide_ids = presentation.slides._sldIdLst
    first = list(slide_ids)[0]
    slide_ids.remove(first)
    slide_ids.append(first)  # slide1.xml is now last in presentation order
    path = save(presentation, tmp_path / "reordered.pptx")

    doc = PptxParser().parse(path)

    assert field_values(doc, "title") == ["two", "three", "one"]
    assert [unit.number for unit in doc.units] == [1, 2, 3]


def test_title_is_not_repeated_in_body(tmp_path: Path) -> None:
    presentation = new_presentation()
    add_content_slide(presentation, "Unique Heading", "plain body")
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    assert doc.units[0].fields["title"] == "Unique Heading"
    assert "Unique Heading" not in doc.units[0].fields["body"]


def test_title_line_breaks_are_collapsed(tmp_path: Path) -> None:
    presentation = new_presentation()
    slide = add_content_slide(presentation, "placeholder", "body")
    title = slide.shapes.title
    assert title is not None
    title.text_frame.text = "Graph\vSearch"
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    assert doc.units[0].fields["title"] == "Graph Search"


def test_slide_without_title_placeholder_has_empty_title(tmp_path: Path) -> None:
    presentation = new_presentation()
    add_content_slide(presentation, None, "body only")
    add_blank_slide(presentation)
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    assert field_values(doc, "title") == ["", ""]
    assert field_values(doc, "body") == ["body only", ""]


def test_multiple_text_frames_are_joined_in_shape_order(tmp_path: Path) -> None:
    presentation = new_presentation()
    slide = add_content_slide(presentation, "Frames", "placeholder text")
    add_text_box(slide, "first box", top_inches=3)
    add_text_box(slide, "second box\nwith two lines", top_inches=5)
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    assert doc.units[0].fields["body"] == (
        "placeholder text\nfirst box\nsecond box\nwith two lines"
    )


def test_grouped_shapes_are_traversed_recursively(tmp_path: Path) -> None:
    presentation = new_presentation()
    slide = add_blank_slide(presentation)
    add_text_box(slide, "outside group")
    outer = slide.shapes.add_group_shape()
    outer_box = outer.shapes.add_textbox(Inches(0), Inches(0), Inches(1), Inches(1))
    outer_box.text_frame.text = "outer member"
    inner = outer.shapes.add_group_shape()
    inner_box = inner.shapes.add_textbox(Inches(0), Inches(0), Inches(1), Inches(1))
    inner_box.text_frame.text = "inner member"
    next_slide = add_blank_slide(presentation)
    add_text_box(next_slide, "other slide")
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    assert doc.units[0].fields["body"] == "outside group\nouter member\ninner member"
    assert doc.units[1].fields["body"] == "other slide"


def test_excessively_nested_groups_raise(tmp_path: Path) -> None:
    presentation = new_presentation()
    slide = add_blank_slide(presentation)
    group = slide.shapes.add_group_shape()
    for _ in range(MAX_GROUP_DEPTH + 2):
        group = group.shapes.add_group_shape()
    path = save(presentation, tmp_path / "deep.pptx")

    with pytest.raises(ParseError, match="nests grouped shapes"):
        PptxParser().parse(path)


def test_table_text_goes_to_body_one_line_per_row(tmp_path: Path) -> None:
    presentation = new_presentation()
    slide = add_content_slide(presentation, "Tables", None)
    add_table(slide, [["Name", "Cost"], ["Dijkstra", "O(E log V)"], ["", ""]])
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    # The all-empty row is dropped; cells are tab separated.
    assert doc.units[0].fields["body"] == "Name\tCost\nDijkstra\tO(E log V)"


def test_notes_are_read_without_creating_notes_for_other_slides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    presentation = new_presentation()
    add_content_slide(presentation, "With", "b", notes="remember this")
    add_content_slide(presentation, "Without", "b")
    path = save(presentation, tmp_path / "t.pptx")

    # Keep a handle on the presentation object the parser actually loads.
    loaded: list[PresentationType] = []

    def spying_presentation(file: str) -> PresentationType:
        opened = Presentation(file)
        loaded.append(opened)
        return opened

    monkeypatch.setattr(pptx_module, "Presentation", spying_presentation)

    doc = PptxParser().parse(path)

    assert field_values(doc, "notes") == ["remember this", ""]
    # Reading notes must not create a notes slide where none existed.
    assert [slide.has_notes_slide for slide in loaded[0].slides] == [True, False]
    # And the source file is untouched.
    reopened = Presentation(str(path))
    assert [slide.has_notes_slide for slide in reopened.slides] == [True, False]


def test_empty_presentation_is_valid_with_a_warning(tmp_path: Path) -> None:
    path = save(new_presentation(), tmp_path / "empty deck.pptx")

    doc = PptxParser().parse(path)

    assert list(doc.units) == []
    assert doc.title == "empty deck"
    assert len(doc.warnings) == 1
    assert doc.warnings[0].startswith("no_slides:")


def test_empty_slide_is_kept_and_is_not_an_error(tmp_path: Path) -> None:
    presentation = new_presentation(title="Deck")
    add_blank_slide(presentation)
    doc = PptxParser().parse(save(presentation, tmp_path / "t.pptx"))

    assert len(doc.units) == 1
    assert dict(doc.units[0].fields) == {
        "doc_title": "Deck",
        "title": "",
        "body": "",
        "notes": "",
    }
    assert doc.warnings == []


def test_title_falls_back_to_filename_stem(tmp_path: Path) -> None:
    presentation = new_presentation()
    add_blank_slide(presentation)
    doc = PptxParser().parse(save(presentation, tmp_path / "week 3.pptx"))

    assert doc.title == "week 3"
    assert doc.units[0].fields["doc_title"] == "week 3"


def test_slide_number_date_and_footer_placeholders_are_boilerplate() -> None:
    def shape(kind: PP_PLACEHOLDER | None) -> SimpleNamespace:
        return SimpleNamespace(
            is_placeholder=kind is not None,
            placeholder_format=SimpleNamespace(type=kind),
        )

    assert _is_boilerplate(shape(PP_PLACEHOLDER.SLIDE_NUMBER))  # type: ignore[arg-type]
    assert _is_boilerplate(shape(PP_PLACEHOLDER.DATE))  # type: ignore[arg-type]
    assert _is_boilerplate(shape(PP_PLACEHOLDER.FOOTER))  # type: ignore[arg-type]
    assert not _is_boilerplate(shape(PP_PLACEHOLDER.BODY))  # type: ignore[arg-type]
    assert not _is_boilerplate(shape(None))  # type: ignore[arg-type]


def test_corrupt_package_raises(tmp_path: Path) -> None:
    good = save(new_presentation(), tmp_path / "good.pptx")
    broken = corrupt_zip_copy(good, tmp_path / "broken.pptx")

    with pytest.raises(ParseError, match="broken.pptx.*corrupt"):
        PptxParser().parse(broken)


def test_zip_that_is_not_a_presentation_raises(tmp_path: Path) -> None:
    path = zip_without_presentation(tmp_path / "other.pptx")

    with pytest.raises(ParseError, match="not a valid PowerPoint presentation"):
        PptxParser().parse(path)


def test_random_bytes_raise(tmp_path: Path) -> None:
    path = tmp_path / "noise.pptx"
    path.write_bytes(bytes(range(256)) * 4)

    with pytest.raises(ParseError, match="not a valid PPTX file"):
        PptxParser().parse(path)


def test_encrypted_or_legacy_office_file_raises(tmp_path: Path) -> None:
    path = tmp_path / "locked.pptx"
    path.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 512)

    with pytest.raises(ParseError, match="password-protected"):
        PptxParser().parse(path)


def test_pdf_renamed_to_pptx_is_rejected(tmp_path: Path) -> None:
    renamed = tmp_path / "fake.pptx"
    renamed.write_bytes((FIXTURE_DIR / "sample.pdf").read_bytes())

    with pytest.raises(ParseError, match="not a valid PPTX file.*PDF"):
        PptxParser().parse(renamed)


def test_slide_limit_is_enforced(tmp_path: Path) -> None:
    presentation = new_presentation()
    for _ in range(3):
        add_blank_slide(presentation)
    path = save(presentation, tmp_path / "long.pptx")

    with pytest.raises(ParseError, match="has 3 slides; the limit is 2"):
        PptxParser(max_units=2).parse(path)


def test_unpacked_size_limit_is_enforced() -> None:
    with pytest.raises(ParseError, match="expands to"):
        PptxParser(max_uncompressed_bytes=1024).parse(FIXTURE_DIR / "sample.pptx")


def test_file_size_limit_is_enforced() -> None:
    with pytest.raises(ParseError, match="too large"):
        PptxParser(max_file_bytes=100).parse(FIXTURE_DIR / "sample.pptx")


def test_unicode_and_spaces_in_path(tmp_path: Path) -> None:
    presentation = new_presentation()
    add_content_slide(presentation, "Привет", "Héllo wörld 日本語")
    doc = PptxParser().parse(save(presentation, tmp_path / "résumé ñ deck.pptx"))

    assert doc.units[0].fields["title"] == "Привет"
    assert doc.units[0].fields["body"] == "Héllo wörld 日本語"


def test_parser_version_names_the_library() -> None:
    version = PptxParser().version
    assert version.startswith("pptx-1/python-pptx-")
    assert version.rsplit("-", 1)[-1] != "unknown"
