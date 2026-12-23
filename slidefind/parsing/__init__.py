"""Document parsing: files to ParsedDocument. Knows nothing about analysis or storage."""

from .pdf import PdfParser
from .pptx import PptxParser
from .registry import ParserRegistry, default_registry

__all__ = ["PdfParser", "PptxParser", "ParserRegistry", "default_registry"]
