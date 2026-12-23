"""PDF parsing with pypdfium2: one unit per page, text in ``body``."""

import threading
from pathlib import Path
from typing import ClassVar

import pypdfium2 as pdfium

from slidefind.models import FieldName, ParsedDocument, ParsedUnit, ParseError

from .common import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_UNITS,
    WARNING_IMAGE_ONLY_PAGE,
    check_file,
    clean_text,
    describe_wrong_content,
    library_version,
    warning,
)

# PDFium is not thread-safe. Every call into it happens under this lock, so
# concurrent callers are serialised instead of corrupting each other.
_PDFIUM_LOCK = threading.Lock()

_PASSWORD_ERROR: int = pdfium.raw.FPDF_ERR_PASSWORD
_IMAGE_OBJECT: int = pdfium.raw.FPDF_PAGEOBJ_IMAGE

# PDF Info dictionary key -> metadata key shared with the PPTX parser.
_METADATA_KEYS = {
    "Title": "title",
    "Author": "author",
    "Subject": "subject",
    "Keywords": "keywords",
    "Creator": "creator",
    "Producer": "producer",
    "CreationDate": "created",
    "ModDate": "modified",
}


class PdfParser:
    extensions: frozenset[str] = frozenset({".pdf"})
    version: str = f"pdf-1/pypdfium2-{library_version('pypdfium2')}"

    _EXPECTED: ClassVar[str] = "PDF"

    def __init__(
        self,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_units: int = DEFAULT_MAX_UNITS,
    ) -> None:
        self.max_file_bytes = max_file_bytes
        self.max_units = max_units

    def parse(self, path: Path) -> ParsedDocument:
        """Parse a PDF. Raises ParseError for every failure, never a library error."""
        try:
            return self._parse(path)
        except ParseError:
            raise
        except Exception as exc:  # nothing from pypdfium2 may escape
            raise ParseError(
                f"could not read PDF '{path.name}' ({type(exc).__name__}: {exc})"
            ) from exc

    def _parse(self, path: Path) -> ParsedDocument:
        header = check_file(path, self.extensions, self.max_file_bytes, self._EXPECTED)
        if b"%PDF-" not in header:
            raise describe_wrong_content(path.name, header, self._EXPECTED)

        with _PDFIUM_LOCK:
            document = self._open(path)
            try:
                return self._extract(path, document)
            finally:
                document.close()

    @staticmethod
    def _open(path: Path) -> pdfium.PdfDocument:
        try:
            return pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            if _error_code(exc) == _PASSWORD_ERROR:
                raise ParseError(
                    f"'{path.name}' is password-protected (encrypted); "
                    "encrypted PDFs are not supported"
                ) from exc
            raise ParseError(f"'{path.name}' is corrupt or not a readable PDF ({exc})") from exc

    def _extract(self, path: Path, document: pdfium.PdfDocument) -> ParsedDocument:
        page_count = len(document)
        if page_count > self.max_units:
            raise ParseError(
                f"'{path.name}' has {page_count} pages; the limit is {self.max_units}"
            )

        metadata = _read_metadata(document)
        title = metadata.get("title", "").strip() or path.stem
        warnings: list[str] = []

        units: list[ParsedUnit] = []
        for index in range(page_count):
            number = index + 1
            body, has_images = _read_page(document, index, number, path.name)
            if not body and has_images:
                warnings.append(
                    warning(
                        WARNING_IMAGE_ONLY_PAGE,
                        f"page {number} has no extractable text but contains images; "
                        "OCR is not performed",
                    )
                )
            fields: dict[FieldName, str] = {
                "doc_title": title,
                "title": "",
                "body": body,
                "notes": "",
            }
            units.append(ParsedUnit(number=number, kind="page", fields=fields))

        return ParsedDocument(
            file_type="pdf",
            title=title,
            metadata=metadata,
            units=units,
            warnings=warnings,
        )


def _error_code(exc: pdfium.PdfiumError) -> int | None:
    # PdfiumError exposes the PDFium error code as ``err_code`` on instances.
    code = getattr(exc, "err_code", None)
    return code if isinstance(code, int) else None


def _read_metadata(document: pdfium.PdfDocument) -> dict[str, str]:
    raw = document.get_metadata_dict(skip_empty=True)
    metadata: dict[str, str] = {}
    for source_key, key in _METADATA_KEYS.items():
        value = clean_text(str(raw.get(source_key, "")))
        if value:
            metadata[key] = value
    return metadata


def _read_page(
    document: pdfium.PdfDocument, index: int, number: int, name: str
) -> tuple[str, bool]:
    """Return (text, has_images) for one page, releasing PDFium objects at once."""
    try:
        page = document[index]
        try:
            textpage = page.get_textpage()
            try:
                body = clean_text(textpage.get_text_range())
            finally:
                textpage.close()
            has_images = False
            if not body:
                images = page.get_objects(filter=[_IMAGE_OBJECT])
                has_images = any(True for _ in images)
            return body, has_images
        finally:
            page.close()
    except pdfium.PdfiumError as exc:
        raise ParseError(f"could not read page {number} of '{name}' ({exc})") from exc
