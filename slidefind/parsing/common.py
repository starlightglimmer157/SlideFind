"""Helpers shared by the PDF and PPTX parsers.

This module only knows about files and strings. It does not tokenize text and
does not touch storage.
"""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from slidefind.models import FieldName, ParseError

# Limits applied by default. Each parser accepts overrides in its constructor.
DEFAULT_MAX_FILE_BYTES = 512 * 1024 * 1024
DEFAULT_MAX_UNITS = 10_000

HEADER_BYTES = 1024
OFFICE_LOCK_PREFIX = "~$"
ZIP_MAGIC = b"PK\x03\x04"
OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")

ALL_FIELDS: tuple[FieldName, ...] = ("doc_title", "title", "body", "notes")

# Warning codes. Every warning string is "<code>: <human readable detail>".
WARNING_IMAGE_ONLY_PAGE = "image_only_page"
WARNING_NO_SLIDES = "no_slides"


def warning(code: str, detail: str) -> str:
    return f"{code}: {detail}"


def is_office_lock_file(path: Path) -> bool:
    """True for the hidden owner files Office creates next to open documents."""
    return path.name.startswith(OFFICE_LOCK_PREFIX)


def library_version(distribution: str) -> str:
    try:
        return version(distribution)
    except PackageNotFoundError:  # pragma: no cover - dependency is pinned
        return "unknown"


def clean_text(text: str) -> str:
    """Normalise text from a document without altering its words.

    Line endings become "\\n", NUL and vertical-tab characters are handled, and
    lone surrogates (which cannot be stored as UTF-8) are replaced. Wording and
    case are untouched: tokenization belongs to the analyzer.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x0b", "\n")
    text = text.replace("\x00", "")
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    return text.strip()


def check_file(
    path: Path,
    extensions: frozenset[str],
    max_file_bytes: int,
    kind_label: str,
) -> bytes:
    """Validate that ``path`` is a readable, non-empty file of the right type.

    Returns the first bytes of the file so the caller can check the format.
    Raises ParseError with a readable reason for every failure.
    """
    if is_office_lock_file(path):
        raise ParseError(
            f"'{path.name}' is an Office temporary lock file, not a document; skip it"
        )
    suffix = path.suffix.lower()
    if suffix not in extensions:
        wanted = ", ".join(sorted(extensions))
        shown = suffix or "(none)"
        raise ParseError(
            f"unsupported file extension {shown} for '{path.name}'; "
            f"the {kind_label} parser handles {wanted}"
        )
    try:
        stat = path.stat()
    except FileNotFoundError as exc:
        raise ParseError(f"file not found: {path}") from exc
    except OSError as exc:
        raise ParseError(f"cannot access file '{path.name}': {exc.strerror or exc}") from exc
    if not path.is_file():
        raise ParseError(f"'{path.name}' is not a regular file")
    if stat.st_size == 0:
        raise ParseError(f"'{path.name}' is empty (zero bytes)")
    if stat.st_size > max_file_bytes:
        raise ParseError(
            f"'{path.name}' is too large to parse: {_mib(stat.st_size)} MiB "
            f"(limit {_mib(max_file_bytes)} MiB)"
        )
    try:
        with path.open("rb") as handle:
            return handle.read(HEADER_BYTES)
    except OSError as exc:
        raise ParseError(f"cannot read file '{path.name}': {exc.strerror or exc}") from exc


def describe_wrong_content(name: str, header: bytes, expected: str) -> ParseError:
    """Build the error for a file whose bytes do not match its extension."""
    if header.startswith(b"%PDF-"):
        actual = "a PDF document"
    elif header.startswith(ZIP_MAGIC):
        actual = "a ZIP-based file (for example another Office format)"
    elif header.startswith(OLE_MAGIC):
        actual = "an old-style binary Office file or an encrypted Office file"
    else:
        actual = "unrecognised data"
    return ParseError(f"'{name}' is not a valid {expected} file; its content looks like {actual}")


def _mib(size: int) -> str:
    return f"{size / (1024 * 1024):.1f}"
