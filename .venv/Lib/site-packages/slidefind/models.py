from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping, Protocol, Sequence

FieldName = Literal["doc_title", "title", "body", "notes"]
Space = Literal["exact", "stem"]
UnitKind = Literal["page", "slide"]


class ParseError(Exception):
    """Raised when a parser cannot produce a parsed document."""


@dataclass(frozen=True)
class ParsedUnit:
    number: int
    kind: UnitKind
    fields: Mapping[FieldName, str]


@dataclass(frozen=True)
class ParsedDocument:
    file_type: Literal["pdf", "pptx"]
    title: str
    metadata: Mapping[str, str]
    units: Sequence[ParsedUnit]
    warnings: Sequence[str]


@dataclass(frozen=True)
class Token:
    exact: str
    stem: str
    position: int
    start: int
    end: int


class Parser(Protocol):
    extensions: frozenset[str]
    version: str

    def parse(self, path: Path) -> ParsedDocument: ...


class Analyzer(Protocol):
    version: str

    def analyze(self, text: str) -> list[Token]: ...


@dataclass(frozen=True)
class Posting:
    unit_id: int
    field: FieldName
    positions: tuple[int, ...]


@dataclass(frozen=True)
class CorpusStats:
    unit_count: int
    avg_field_len: Mapping[FieldName, float]


class IndexReader(Protocol):
    def stats(self, collection_id: int) -> CorpusStats: ...

    def postings(self, collection_id: int, term: str, space: Space) -> list[Posting]: ...

    def field_lengths(
        self, unit_ids: Sequence[int]
    ) -> Mapping[int, Mapping[FieldName, int]]: ...


class IndexWriter(Protocol):
    def upsert_document(
        self,
        collection_id: int,
        content_hash: str,
        doc: ParsedDocument,
        analyzer: Analyzer,
    ) -> int: ...

    def delete_document(self, document_id: int) -> None: ...


@dataclass(frozen=True)
class TermScore:
    term: str
    idf: float
    weighted_tf: float
    score: float


@dataclass(frozen=True)
class ScoredUnit:
    unit_id: int
    score: float
    terms: tuple[TermScore, ...]


class Ranker(Protocol):
    def rank(
        self,
        stats: CorpusStats,
        postings: Mapping[str, Sequence[Posting]],
        lengths: Mapping[int, Mapping[FieldName, int]],
    ) -> list[ScoredUnit]: ...
