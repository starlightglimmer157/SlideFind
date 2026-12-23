"""Test helpers for the index: a fake analyzer and document builders.

The fake analyzer stands in for B2. It is deliberately simple and makes the
expected postings easy to compute by hand.
"""

from collections.abc import Mapping, Sequence

from slidefind.index import IndexStore
from slidefind.models import FieldName, ParsedDocument, ParsedUnit, Token

PARSER_VERSIONS = {"pdf": "pdf-test-1", "pptx": "pptx-test-1"}


class FakeAnalyzer:
    """Splits on whitespace.

    exact = lowercased word; stem = exact without a trailing "s".
    A word containing "/" is a compound: the compound token shares the first
    part's position and the parts take consecutive positions, like the real
    analyzer's TCP/IP rule.
    """

    version = "fake-analyzer-1"

    def __init__(self, fail_on: str | None = None):
        self.fail_on = fail_on
        self.calls = 0

    def analyze(self, text: str) -> list[Token]:
        self.calls += 1
        tokens: list[Token] = []
        position = 0
        offset = 0
        for word in text.split():
            start = text.index(word, offset)
            offset = start + len(word)
            if self.fail_on is not None and word == self.fail_on:
                raise RuntimeError(f"analyzer failed on {word!r}")
            exact = word.lower()
            if "/" in exact:
                tokens.append(Token(exact, exact, position, start, offset))
                part_start = start
                for part in exact.split("/"):
                    tokens.append(
                        Token(part, _stem(part), position, part_start, part_start + len(part))
                    )
                    part_start += len(part) + 1
                    position += 1
                continue
            tokens.append(Token(exact, _stem(exact), position, start, offset))
            position += 1
        return tokens


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def unit(
    number: int,
    body: str = "",
    title: str = "",
    notes: str = "",
    doc_title: str = "",
    kind: str = "page",
) -> ParsedUnit:
    fields: dict[FieldName, str] = {}
    for name, value in (
        ("doc_title", doc_title),
        ("title", title),
        ("body", body),
        ("notes", notes),
    ):
        if value:
            fields[name] = value  # type: ignore[index]
    return ParsedUnit(number=number, kind=kind, fields=fields)  # type: ignore[arg-type]


def document(
    units: Sequence[ParsedUnit],
    title: str = "Doc",
    file_type: str = "pdf",
    metadata: Mapping[str, str] | None = None,
) -> ParsedDocument:
    return ParsedDocument(
        file_type=file_type,  # type: ignore[arg-type]
        title=title,
        metadata=dict(metadata or {}),
        units=list(units),
        warnings=[],
    )


def counts(store: IndexStore) -> dict[str, int]:
    """Row counts per table, read through a test-only connection query."""
    connection = store._connection
    tables = ("collections", "documents", "files", "units", "unit_fields", "terms", "postings")
    return {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in tables
    }


def orphans(store: IndexStore) -> dict[str, int]:
    """Rows whose parent is missing. All zero in a consistent index."""
    connection = store._connection
    # name: (table, condition); counted as SELECT COUNT(*) FROM table WHERE condition
    checks = {
        "units": ("units", "document_id NOT IN (SELECT id FROM documents)"),
        "unit_fields": ("unit_fields", "unit_id NOT IN (SELECT id FROM units)"),
        "postings_unit": ("postings", "unit_id NOT IN (SELECT id FROM units)"),
        "postings_term": ("postings", "term_id NOT IN (SELECT id FROM terms)"),
        "unused_terms": ("terms", "id NOT IN (SELECT term_id FROM postings)"),
        "files_document": (
            "files",
            "document_id IS NOT NULL AND document_id NOT IN (SELECT id FROM documents)",
        ),
        "fk_violations": ("pragma_foreign_key_check", "1"),
    }
    return {
        name: connection.execute(f"SELECT COUNT(*) FROM {table} WHERE {condition}").fetchone()[0]
        for name, (table, condition) in checks.items()
    }


NO_ORPHANS = {
    "units": 0,
    "unit_fields": 0,
    "postings_unit": 0,
    "postings_term": 0,
    "unused_terms": 0,
    "files_document": 0,
    "fk_violations": 0,
}
