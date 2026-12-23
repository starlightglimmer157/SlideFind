import ast
import dataclasses
from pathlib import Path

import pypdfium2
import pytest

import slidefind.parsing.pdf as pdf_module
import slidefind.parsing.pptx as pptx_module
from slidefind.models import ParsedDocument, ParsedUnit, ParseError, Parser
from slidefind.parsing import ParserRegistry, PdfParser, PptxParser, default_registry
from slidefind.parsing.__main__ import summarize
from slidefind.parsing.common import clean_text
from tests.fixtures.builders import add_blank_slide, new_presentation, save

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures"
PARSING_DIR = Path(pdf_module.__file__).parent


def as_parser(parser: Parser) -> Parser:
    return parser


def make_bad_files(tmp_path: Path) -> dict[str, Path]:
    files = {
        "zero_pdf": tmp_path / "zero.pdf",
        "zero_pptx": tmp_path / "zero.pptx",
        "text_as_pdf": tmp_path / "text.pdf",
        "text_as_pptx": tmp_path / "text.pptx",
        "directory_named_pdf": tmp_path / "folder.pdf",
        "missing_pdf": tmp_path / "missing.pdf",
        "missing_pptx": tmp_path / "missing.pptx",
        "lock_pptx": tmp_path / "~$deck.pptx",
        "lock_pdf": tmp_path / "~$paper.pdf",
        "txt": tmp_path / "notes.txt",
        "legacy_ppt": tmp_path / "old.ppt",
        "no_extension": tmp_path / "README",
    }
    files["zero_pdf"].write_bytes(b"")
    files["zero_pptx"].write_bytes(b"")
    files["text_as_pdf"].write_text("just some words", encoding="utf-8")
    files["text_as_pptx"].write_text("just some words", encoding="utf-8")
    files["directory_named_pdf"].mkdir()
    files["lock_pptx"].write_bytes(b"\x05Vaishnavi" + b"\x00" * 50)
    files["lock_pdf"].write_bytes(b"\x05Vaishnavi" + b"\x00" * 50)
    files["txt"].write_text("plain", encoding="utf-8")
    files["legacy_ppt"].write_bytes(bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 100)
    files["no_extension"].write_text("readme", encoding="utf-8")
    return files


EXPECTED_REASON = {
    "zero_pdf": "empty (zero bytes)",
    "zero_pptx": "empty (zero bytes)",
    "text_as_pdf": "not a valid PDF file",
    "text_as_pptx": "not a valid PPTX file",
    "directory_named_pdf": "not a regular file",
    "missing_pdf": "file not found",
    "missing_pptx": "file not found",
    "lock_pptx": "Office temporary lock file",
    "lock_pdf": "Office temporary lock file",
    "txt": "unsupported file type .txt",
    "legacy_ppt": "unsupported file type .ppt",
    "no_extension": "unsupported file type (none)",
}


@pytest.mark.parametrize("case", sorted(EXPECTED_REASON))
def test_registry_failures_raise_parse_error_with_a_readable_reason(
    tmp_path: Path, case: str
) -> None:
    path = make_bad_files(tmp_path)[case]

    with pytest.raises(ParseError) as caught:
        default_registry().parse(path)

    assert type(caught.value) is ParseError
    assert EXPECTED_REASON[case] in str(caught.value)


def test_unsupported_extension_is_rejected_by_each_parser_directly(tmp_path: Path) -> None:
    files = make_bad_files(tmp_path)

    with pytest.raises(ParseError, match="unsupported file extension .txt.*handles .pdf"):
        PdfParser().parse(files["txt"])
    with pytest.raises(ParseError, match="unsupported file extension .ppt.*handles .pptx"):
        PptxParser().parse(files["legacy_ppt"])
    with pytest.raises(ParseError, match="lock file"):
        PptxParser().parse(files["lock_pptx"])
    with pytest.raises(ParseError, match="empty"):
        PptxParser().parse(files["zero_pptx"])
    with pytest.raises(ParseError, match="empty"):
        PdfParser().parse(files["zero_pdf"])


def test_failure_is_distinguishable_from_an_empty_document(tmp_path: Path) -> None:
    empty_deck = save(new_presentation(), tmp_path / "empty.pptx")
    parsed = default_registry().parse(empty_deck)
    assert isinstance(parsed, ParsedDocument)
    assert list(parsed.units) == []

    with pytest.raises(ParseError):
        default_registry().parse(FIXTURE_DIR / "corrupt.pdf")


@pytest.mark.parametrize(
    "error",
    [RuntimeError("boom"), ValueError("bad"), KeyError("part"), MemoryError(), OSError("disk")],
)
def test_library_errors_never_leak_from_pdf_parser(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def explode(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(pypdfium2, "PdfDocument", explode)

    with pytest.raises(ParseError) as caught:
        PdfParser().parse(FIXTURE_DIR / "sample.pdf")
    assert type(caught.value) is ParseError
    assert "sample.pdf" in str(caught.value)


def test_failure_while_reading_a_page_raises_parse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(*_: object, **__: object) -> None:
        raise ZeroDivisionError("page parse failed")

    monkeypatch.setattr(pdf_module, "_read_page", explode)

    with pytest.raises(ParseError, match="ZeroDivisionError"):
        PdfParser().parse(FIXTURE_DIR / "sample.pdf")


@pytest.mark.parametrize("error", [RuntimeError("boom"), KeyError("part"), AttributeError("x")])
def test_library_errors_never_leak_from_pptx_parser(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def explode(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(pptx_module, "Presentation", explode)

    with pytest.raises(ParseError) as caught:
        PptxParser().parse(FIXTURE_DIR / "sample.pptx")
    assert type(caught.value) is ParseError
    assert "sample.pptx" in str(caught.value)


def test_failure_while_reading_a_slide_raises_parse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(*_: object, **__: object) -> None:
        raise LookupError("shape tree broken")

    monkeypatch.setattr(pptx_module, "_slide_body", explode)

    with pytest.raises(ParseError, match="LookupError"):
        PptxParser().parse(FIXTURE_DIR / "sample.pptx")


def test_parsed_structures_follow_the_frozen_contracts() -> None:
    registry = default_registry()
    for name in ("sample.pdf", "sample.pptx"):
        doc = registry.parse(FIXTURE_DIR / name)

        assert isinstance(doc, ParsedDocument)
        assert dataclasses.is_dataclass(doc)
        assert doc.file_type in ("pdf", "pptx")
        assert isinstance(doc.title, str) and doc.title
        assert all(isinstance(k, str) and isinstance(v, str) for k, v in doc.metadata.items())
        assert all(isinstance(w, str) for w in doc.warnings)
        for unit in doc.units:
            assert isinstance(unit, ParsedUnit)
            assert unit.kind == ("page" if doc.file_type == "pdf" else "slide")
            # Every unit carries all four fields, as strings.
            assert set(unit.fields) == {"doc_title", "title", "body", "notes"}
            assert all(isinstance(text, str) for text in unit.fields.values())
            assert unit.fields["doc_title"] == doc.title
        numbers = [unit.number for unit in doc.units]
        assert numbers == list(range(1, len(numbers) + 1))

    with pytest.raises(dataclasses.FrozenInstanceError):
        doc.title = "changed"  # type: ignore[misc]


def test_parsers_satisfy_the_parser_protocol() -> None:
    assert as_parser(PdfParser()).extensions == frozenset({".pdf"})
    assert as_parser(PptxParser()).extensions == frozenset({".pptx"})
    assert PdfParser().version != PptxParser().version


def test_registry_dispatches_by_extension_case_insensitively(tmp_path: Path) -> None:
    registry = default_registry()
    upper = tmp_path / "DECK.PPTX"
    upper.write_bytes((FIXTURE_DIR / "sample.pptx").read_bytes())

    assert registry.extensions == frozenset({".pdf", ".pptx"})
    assert registry.supports(upper)
    assert registry.parse(upper).file_type == "pptx"
    assert registry.parse(FIXTURE_DIR / "sample.pdf").file_type == "pdf"


def test_registry_supports_skips_lock_files_and_unknown_types(tmp_path: Path) -> None:
    registry = default_registry()

    assert not registry.supports(tmp_path / "~$deck.pptx")
    assert not registry.supports(tmp_path / "notes.txt")
    assert not registry.supports(tmp_path / "old.ppt")
    assert registry.supports(tmp_path / "deck.pptx")
    assert [type(p) for p in registry.parsers] == [PdfParser, PptxParser]


def test_registry_rejects_duplicate_extensions() -> None:
    registry = ParserRegistry([PdfParser()])

    with pytest.raises(ValueError, match="already registered"):
        registry.register(PdfParser())


def test_pages_and_slides_do_not_share_state_between_calls(tmp_path: Path) -> None:
    presentation = new_presentation()
    add_blank_slide(presentation)
    path = save(presentation, tmp_path / "a.pptx")
    registry = default_registry()

    first = registry.parse(path)
    second = registry.parse(path)

    assert first == second
    assert first.units is not second.units


def test_clean_text_normalises_without_changing_words() -> None:
    assert clean_text("a\r\nb\rc") == "a\nb\nc"
    assert clean_text("  Mixed CASE kept  ") == "Mixed CASE kept"
    assert clean_text("nul\x00byte") == "nulbyte"
    assert clean_text("line\x0bbreak") == "line\nbreak"
    assert clean_text("bad \ud800 surrogate") == "bad ? surrogate"
    assert clean_text("C++ O(n log n) A*") == "C++ O(n log n) A*"
    assert clean_text("   \r\n  ") == ""


def test_summary_tool_lists_every_file_and_reports_failures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "sample.pdf").write_bytes((FIXTURE_DIR / "sample.pdf").read_bytes())
    (folder / "bad.pdf").write_bytes(b"not a pdf")
    (folder / "~$lock.pptx").write_bytes(b"\x05lock")
    (folder / "notes.txt").write_text("x", encoding="utf-8")

    assert summarize(folder) == 0
    output = capsys.readouterr().out

    assert "sample.pdf\n  type: pdf\n  result: OK" in output
    assert "units: 2  numbers: [1, 2]" in output
    assert "bad.pdf\n  type: pdf\n  result: FAILED: 'bad.pdf' is not a valid PDF file" in output
    assert "~$lock.pptx\n  type: -\n  result: UNSUPPORTED (Office lock file" in output
    assert "notes.txt\n  type: -\n  result: UNSUPPORTED (not a PDF/PPTX" in output
    assert "files=4 parsed=1 failed=1 unsupported=2 pdf_pages=2 pptx_slides=0 warnings=0" in output


def test_parsing_package_does_not_depend_on_analysis_or_storage() -> None:
    forbidden_roots = {"sqlite3", "snowballstemmer", "fastapi", "uvicorn"}
    forbidden_internal = {
        "slidefind.analysis",
        "slidefind.index",
        "slidefind.ranking",
        "slidefind.indexing",
        "slidefind.search",
        "slidefind.api",
        "slidefind.web",
    }
    for source in sorted(PARSING_DIR.glob("*.py")):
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
