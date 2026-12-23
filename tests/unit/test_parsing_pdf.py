from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from slidefind.models import FieldName, ParsedDocument, ParseError
from slidefind.parsing import PdfParser
from tests.fixtures.builders import build_pdf, new_presentation, save

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures"


def field_values(doc: ParsedDocument, field: FieldName) -> list[str]:
    return [unit.fields[field] for unit in doc.units]


def test_sample_pdf_fixture_exact_content() -> None:
    doc = PdfParser().parse(FIXTURE_DIR / "sample.pdf")

    assert doc.file_type == "pdf"
    assert doc.title == "SlideFind PDF Fixture"
    assert doc.warnings == []
    assert [unit.number for unit in doc.units] == [1, 2]
    assert [unit.kind for unit in doc.units] == ["page", "page"]
    assert dict(doc.units[0].fields) == {
        "doc_title": "SlideFind PDF Fixture",
        "title": "",
        "body": (
            "Dijkstra finds shortest paths in a weighted graph.\n"
            "Technical tokens: C++ TCP/IP O(n log n)."
        ),
        "notes": "",
    }
    # A blank page is a valid unit with an empty body, and is not a failure.
    assert dict(doc.units[1].fields) == {
        "doc_title": "SlideFind PDF Fixture",
        "title": "",
        "body": "",
        "notes": "",
    }


def test_sample_pdf_metadata() -> None:
    doc = PdfParser().parse(FIXTURE_DIR / "sample.pdf")

    assert doc.metadata["title"] == "SlideFind PDF Fixture"
    assert doc.metadata["producer"] == "ReportLab PDF Library - (opensource)"
    assert all(value for value in doc.metadata.values())


def test_duplicate_fixture_parses_identically() -> None:
    parser = PdfParser()
    original = parser.parse(FIXTURE_DIR / "sample.pdf")
    duplicate = parser.parse(FIXTURE_DIR / "sample-duplicate.pdf")

    assert original == duplicate


def test_pages_keep_order_numbers_and_boundaries(tmp_path: Path) -> None:
    path = build_pdf(
        tmp_path / "three.pdf",
        ["Alpha one\nAlpha two", "Beta only", "Gamma last"],
        title="Three Pages",
        author="Ada",
    )

    doc = PdfParser().parse(path)

    assert [unit.number for unit in doc.units] == [1, 2, 3]
    assert {unit.kind for unit in doc.units} == {"page"}
    assert field_values(doc, "body") == ["Alpha one\nAlpha two", "Beta only", "Gamma last"]
    assert field_values(doc, "title") == ["", "", ""]
    assert field_values(doc, "notes") == ["", "", ""]
    assert field_values(doc, "doc_title") == ["Three Pages"] * 3
    assert doc.title == "Three Pages"
    assert doc.metadata["author"] == "Ada"
    # Page boundaries: text of one page never appears in another.
    assert "Beta" not in doc.units[0].fields["body"]
    assert "Gamma" not in doc.units[1].fields["body"]


def test_title_falls_back_to_filename_stem(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "lecture notes.pdf", ["Some text"], title="")

    doc = PdfParser().parse(path)

    assert doc.title == "lecture notes"
    assert doc.units[0].fields["doc_title"] == "lecture notes"
    assert "title" not in doc.metadata


def test_blank_page_is_kept_without_warning(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "blank.pdf", ["Text", "", "More text"])

    doc = PdfParser().parse(path)

    assert [unit.number for unit in doc.units] == [1, 2, 3]
    assert field_values(doc, "body") == ["Text", "", "More text"]
    assert doc.warnings == []


def test_image_only_page_is_kept_with_a_warning(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "scan.pdf", ["Has text", None, ""])

    doc = PdfParser().parse(path)

    assert [unit.number for unit in doc.units] == [1, 2, 3]
    assert field_values(doc, "body") == ["Has text", "", ""]
    assert len(doc.warnings) == 1
    assert doc.warnings[0].startswith("image_only_page: page 2 ")
    assert "OCR is not performed" in doc.warnings[0]


def test_encrypted_pdf_raises_readable_error(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "locked.pdf", ["secret"], user_password="hunter2")

    with pytest.raises(ParseError, match="password-protected"):
        PdfParser().parse(path)


def test_corrupt_fixture_raises_readable_error() -> None:
    with pytest.raises(ParseError, match="corrupt.pdf.*not a valid PDF"):
        PdfParser().parse(FIXTURE_DIR / "corrupt.pdf")


def test_truncated_pdf_raises(tmp_path: Path) -> None:
    data = (FIXTURE_DIR / "sample.pdf").read_bytes()
    path = tmp_path / "truncated.pdf"
    path.write_bytes(data[:120])

    with pytest.raises(ParseError, match="truncated.pdf"):
        PdfParser().parse(path)


def test_pdf_header_followed_by_garbage_raises(tmp_path: Path) -> None:
    path = tmp_path / "garbage.pdf"
    path.write_bytes(b"%PDF-1.7\n" + b"\x00\xff garbage " * 50)

    with pytest.raises(ParseError, match="garbage.pdf"):
        PdfParser().parse(path)


def test_pdf_with_zero_pages_is_rejected_by_pdfium(tmp_path: Path) -> None:
    head = (
        b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
    )
    tail = (
        b"xref\n0 3\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n"
        b"trailer<</Size 3/Root 1 0 R>>\nstartxref\n" + str(len(head)).encode() + b"\n%%EOF\n"
    )
    path = tmp_path / "zero_pages.pdf"
    path.write_bytes(head + tail)

    with pytest.raises(ParseError, match="zero_pages.pdf.*corrupt or not a readable PDF"):
        PdfParser().parse(path)


def test_pdf_encrypted_with_empty_user_password_is_parsed(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "open.pdf", ["readable text"], user_password="")

    assert b"/Encrypt" in path.read_bytes()  # the file really is encrypted
    assert PdfParser().parse(path).units[0].fields["body"] == "readable text"


def test_pptx_renamed_to_pdf_is_rejected(tmp_path: Path) -> None:
    pptx = save(new_presentation(), tmp_path / "real.pptx")
    renamed = tmp_path / "fake.pdf"
    renamed.write_bytes(pptx.read_bytes())

    with pytest.raises(ParseError, match="not a valid PDF.*ZIP-based"):
        PdfParser().parse(renamed)


def test_page_limit_is_enforced(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "long.pdf", ["a", "b", "c"])

    with pytest.raises(ParseError, match="has 3 pages; the limit is 2"):
        PdfParser(max_units=2).parse(path)


def test_file_size_limit_is_enforced() -> None:
    with pytest.raises(ParseError, match="too large"):
        PdfParser(max_file_bytes=100).parse(FIXTURE_DIR / "sample.pdf")


def test_unicode_and_spaces_in_path(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "résumé ñ 日本語 deck.pdf", ["Héllo wörld"], title="")

    doc = PdfParser().parse(path)

    assert doc.title == "résumé ñ 日本語 deck"
    assert doc.units[0].fields["body"] == "Héllo wörld"


def test_extension_match_is_case_insensitive(tmp_path: Path) -> None:
    path = build_pdf(tmp_path / "UPPER.PDF", ["shouting"])

    assert PdfParser().parse(path).units[0].fields["body"] == "shouting"


def test_concurrent_calls_are_serialised_and_consistent() -> None:
    parser = PdfParser()
    expected = parser.parse(FIXTURE_DIR / "sample.pdf")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: parser.parse(FIXTURE_DIR / "sample.pdf"), range(12)))

    assert all(result == expected for result in results)


def test_parser_version_names_the_library() -> None:
    version = PdfParser().version
    assert version.startswith("pdf-1/pypdfium2-")
    assert version.rsplit("-", 1)[-1] != "unknown"
