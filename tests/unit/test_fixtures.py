from pathlib import Path

import pypdfium2 as pdfium
from pptx import Presentation

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures"


def test_pdf_has_known_text_and_empty_page() -> None:
    document = pdfium.PdfDocument(FIXTURE_DIR / "sample.pdf")
    try:
        assert len(document) == 2
        first_page_text = document[0].get_textpage().get_text_range()
        second_page_text = document[1].get_textpage().get_text_range()
    finally:
        document.close()

    assert "Dijkstra finds shortest paths" in first_page_text
    assert "C++ TCP/IP O(n log n)" in first_page_text
    assert second_page_text == ""


def test_pdf_duplicate_is_byte_identical_and_corrupt_file_is_invalid() -> None:
    original = (FIXTURE_DIR / "sample.pdf").read_bytes()
    duplicate = (FIXTURE_DIR / "sample-duplicate.pdf").read_bytes()
    corrupt = (FIXTURE_DIR / "corrupt.pdf").read_bytes()

    assert duplicate == original
    assert corrupt and not corrupt.startswith(b"%PDF")


def test_pptx_has_notes_table_and_untitled_slide() -> None:
    presentation = Presentation(str(FIXTURE_DIR / "sample.pptx"))

    assert len(presentation.slides) == 2
    first_slide = presentation.slides[0]
    assert first_slide.shapes.title is not None
    assert first_slide.shapes.title.text == "Graph Search"
    assert any(shape.has_table for shape in first_slide.shapes)
    assert "priority queue implementations" in first_slide.notes_slide.notes_text_frame.text

    second_slide = presentation.slides[1]
    assert second_slide.shapes.title is None
    assert any(
        "deliberately has no title" in shape.text
        for shape in second_slide.shapes
        if shape.has_text_frame
    )
