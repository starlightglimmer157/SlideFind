"""Maps file extensions to parsers."""

from collections.abc import Iterable
from pathlib import Path

from slidefind.models import ParsedDocument, ParseError, Parser

from .common import is_office_lock_file
from .pdf import PdfParser
from .pptx import PptxParser


class ParserRegistry:
    def __init__(self, parsers: Iterable[Parser] = ()) -> None:
        self._by_extension: dict[str, Parser] = {}
        for parser in parsers:
            self.register(parser)

    def register(self, parser: Parser) -> None:
        for extension in parser.extensions:
            key = extension.lower()
            if key in self._by_extension:
                raise ValueError(f"extension {key} is already registered")
            self._by_extension[key] = parser

    @property
    def extensions(self) -> frozenset[str]:
        return frozenset(self._by_extension)

    @property
    def parsers(self) -> list[Parser]:
        """Distinct registered parsers, in a stable order."""
        unique: dict[int, Parser] = {id(p): p for p in self._by_extension.values()}
        return sorted(unique.values(), key=lambda p: p.version)

    def supports(self, path: Path) -> bool:
        """True if ``path`` should be handed to parse().

        Office lock files (``~$name.pptx``) and unknown extensions return False,
        so a scanner can skip them without treating them as errors.
        """
        return self.parser_for(path) is not None

    def parser_for(self, path: Path) -> Parser | None:
        if is_office_lock_file(path):
            return None
        return self._by_extension.get(path.suffix.lower())

    def parse(self, path: Path) -> ParsedDocument:
        """Parse ``path`` with the matching parser.

        Raises ParseError for lock files, unsupported types and every parse failure.
        """
        if is_office_lock_file(path):
            raise ParseError(
                f"'{path.name}' is an Office temporary lock file, not a document; skip it"
            )
        parser = self.parser_for(path)
        if parser is None:
            supported = ", ".join(sorted(self._by_extension)) or "none"
            shown = path.suffix or "(none)"
            raise ParseError(
                f"unsupported file type {shown} for '{path.name}'; supported types: {supported}"
            )
        return parser.parse(path)


def default_registry() -> ParserRegistry:
    """Registry with the PDF and PPTX parsers and their default limits."""
    return ParserRegistry([PdfParser(), PptxParser()])
