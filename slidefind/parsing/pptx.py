"""PPTX parsing with python-pptx: one unit per slide.

Fields per slide: ``title`` (title placeholder), ``body`` (all other text
frames, grouped shapes and tables), ``notes`` (speaker notes) and ``doc_title``.
"""

import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.presentation import Presentation as PresentationType
from pptx.shapes.base import BaseShape
from pptx.slide import Slide

from slidefind.models import FieldName, ParsedDocument, ParsedUnit, ParseError

from .common import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_UNITS,
    OLE_MAGIC,
    WARNING_NO_SLIDES,
    ZIP_MAGIC,
    check_file,
    clean_text,
    describe_wrong_content,
    library_version,
    warning,
)

# Total uncompressed size allowed inside the package. Guards against zip bombs,
# because python-pptx loads the whole package into memory.
DEFAULT_MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_GROUP_DEPTH = 32

# Placeholders that repeat on every slide and carry no content of their own.
_BOILERPLATE_PLACEHOLDERS = frozenset(
    {PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER}
)


class PptxParser:
    extensions: frozenset[str] = frozenset({".pptx"})
    version: str = f"pptx-1/python-pptx-{library_version('python-pptx')}"

    _EXPECTED: ClassVar[str] = "PPTX"

    def __init__(
        self,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        max_units: int = DEFAULT_MAX_UNITS,
        max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_BYTES,
    ) -> None:
        self.max_file_bytes = max_file_bytes
        self.max_units = max_units
        self.max_uncompressed_bytes = max_uncompressed_bytes

    def parse(self, path: Path) -> ParsedDocument:
        """Parse a PPTX. Raises ParseError for every failure, never a library error."""
        try:
            return self._parse(path)
        except ParseError:
            raise
        except Exception as exc:  # nothing from python-pptx, zipfile or lxml may escape
            raise ParseError(
                f"could not read presentation '{path.name}' ({type(exc).__name__}: {exc})"
            ) from exc

    def _parse(self, path: Path) -> ParsedDocument:
        header = check_file(path, self.extensions, self.max_file_bytes, self._EXPECTED)
        if header.startswith(OLE_MAGIC):
            raise ParseError(
                f"'{path.name}' is an old-style binary Office file or a password-protected "
                "(encrypted) presentation; neither is supported"
            )
        if not header.startswith(ZIP_MAGIC):
            raise describe_wrong_content(path.name, header, self._EXPECTED)
        self._check_archive(path)

        try:
            presentation = Presentation(str(path))
        except Exception as exc:
            raise ParseError(
                f"'{path.name}' is corrupt or not a valid PowerPoint presentation "
                f"({type(exc).__name__}: {exc})"
            ) from exc
        return self._extract(path, presentation)

    def _check_archive(self, path: Path) -> None:
        try:
            with zipfile.ZipFile(path) as archive:
                total = sum(info.file_size for info in archive.infolist())
        except zipfile.BadZipFile as exc:
            raise ParseError(f"'{path.name}' is corrupt (not a valid ZIP archive): {exc}") from exc
        if total > self.max_uncompressed_bytes:
            raise ParseError(
                f"'{path.name}' expands to {total // (1024 * 1024)} MiB when unpacked; "
                f"the limit is {self.max_uncompressed_bytes // (1024 * 1024)} MiB"
            )

    def _extract(self, path: Path, presentation: PresentationType) -> ParsedDocument:
        slide_count = len(presentation.slides)
        if slide_count > self.max_units:
            raise ParseError(
                f"'{path.name}' has {slide_count} slides; the limit is {self.max_units}"
            )

        metadata = _read_metadata(presentation)
        title = metadata.get("title", "").strip() or path.stem
        warnings: list[str] = []
        if slide_count == 0:
            warnings.append(warning(WARNING_NO_SLIDES, "the presentation contains no slides"))

        units: list[ParsedUnit] = []
        for number, slide in enumerate(presentation.slides, start=1):
            fields: dict[FieldName, str] = {
                "doc_title": title,
                "title": _slide_title(slide),
                "body": _slide_body(slide, path.name, number),
                "notes": _slide_notes(slide),
            }
            units.append(ParsedUnit(number=number, kind="slide", fields=fields))

        return ParsedDocument(
            file_type="pptx",
            title=title,
            metadata=metadata,
            units=units,
            warnings=warnings,
        )


def _read_metadata(presentation: PresentationType) -> dict[str, str]:
    props = presentation.core_properties
    candidates = {
        "title": props.title,
        "author": props.author,
        "subject": props.subject,
        "keywords": props.keywords,
        "last_modified_by": props.last_modified_by,
        "created": props.created.isoformat() if props.created else "",
        "modified": props.modified.isoformat() if props.modified else "",
    }
    metadata: dict[str, str] = {}
    for key, value in candidates.items():
        cleaned = clean_text(value or "")
        if cleaned:
            metadata[key] = cleaned
    return metadata


def _slide_title(slide: Slide) -> str:
    shape = slide.shapes.title
    if shape is None or not shape.has_text_frame:
        return ""
    # A title is one line of text; collapse line breaks inside it.
    return " ".join(clean_text(shape.text_frame.text).split())


def _slide_notes(slide: Slide) -> str:
    # Reading ``notes_slide`` on a slide without notes would create one.
    if not slide.has_notes_slide:
        return ""
    frame = slide.notes_slide.notes_text_frame
    return clean_text(frame.text) if frame is not None else ""


def _slide_body(slide: Slide, name: str, number: int) -> str:
    title_shape = slide.shapes.title
    title_id = title_shape.shape_id if title_shape is not None else None
    parts: list[str] = []
    _collect_text(slide.shapes, title_id, parts, depth=0, where=f"'{name}' slide {number}")
    return "\n".join(parts)


def _collect_text(
    shapes: Iterable[BaseShape],
    skip_shape_id: int | None,
    parts: list[str],
    depth: int,
    where: str,
) -> None:
    if depth > MAX_GROUP_DEPTH:
        raise ParseError(f"{where} nests grouped shapes more than {MAX_GROUP_DEPTH} levels deep")
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            # Grouped shapes: recurse. Only GroupShape has a ``shapes`` collection.
            _collect_text(getattr(shape, "shapes", ()), None, parts, depth + 1, where)
            continue
        if skip_shape_id is not None and shape.shape_id == skip_shape_id:
            continue  # the title placeholder goes to the title field, not the body
        if _is_boilerplate(shape):
            continue
        if shape.has_text_frame:
            text = clean_text(shape.text_frame.text)  # type: ignore[attr-defined]
            if text:
                parts.append(text)
        elif shape.has_table:
            parts.extend(_table_rows(shape.table))  # type: ignore[attr-defined]


def _is_boilerplate(shape: BaseShape) -> bool:
    if not shape.is_placeholder:
        return False
    return shape.placeholder_format.type in _BOILERPLATE_PLACEHOLDERS


def _table_rows(table: object) -> list[str]:
    """One line per row, cells separated by a tab. Empty cells and rows are dropped."""
    rows: list[str] = []
    for row in table.rows:  # type: ignore[attr-defined]
        cells = [clean_text(cell.text) for cell in row.cells]
        line = "\t".join(cell for cell in cells if cell)
        if line:
            rows.append(line)
    return rows
