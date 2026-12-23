"""Response models beyond the frozen ``schemas.py`` and the conversions from
internal objects to API models.

Every response is built field by field from these models, so no internal
dataclass is serialized directly.

Extensions to the SPEC shapes are additive only: ``SearchHit`` is the SPEC
``SearchResult`` plus ``document_title``, and its snippet adds ``field``.
Dropping those two keys gives exactly the SPEC ``SearchResponse``.
"""

from pathlib import PurePosixPath
from typing import Literal

from slidefind.index import Collection, DocumentRecord
from slidefind.indexing import FileIssue, JobStatus
from slidefind.models import FieldName
from slidefind.search import SearchPage, SearchResult

from .schemas import (
    ApiModel,
    CollectionResponse,
    DocumentResponse,
    Explanation,
    JobResponse,
    Snippet,
)
from .schemas import SearchResult as SpecSearchResult

SnippetField = Literal["title", "body", "notes"]
FileType = Literal["pdf", "pptx"]
UnitKind = Literal["page", "slide"]
# Fields joined into a unit's text, in order. doc_title is the same on every unit.
UNIT_TEXT_FIELDS: tuple[FieldName, ...] = ("title", "body", "notes")


class HealthResponse(ApiModel):
    status: Literal["ok"]
    version: str


class IssueResponse(ApiModel):
    path: str  # relative to the collection root, "/" separated; "." is the root
    kind: str
    message: str


class JobReportResponse(ApiModel):
    """Every counter of a job. Final once ``finished`` is true."""

    id: int
    state: Literal["pending", "running", "completed", "failed"]
    finished: bool
    collection_id: int
    full: bool
    total: int
    done: int
    skipped: int
    failed: int
    indexed: int
    relinked: int
    duplicates: int
    unsupported: int
    removed: int
    documents_deleted: int
    complete: bool
    current: str | None
    errors: list[str]
    issues: list[IssueResponse]
    created_at: str
    finished_at: str | None


class SearchSnippet(Snippet):
    field: SnippetField | None  # where the snippet text came from


class SearchHit(SpecSearchResult):
    document_title: str
    snippet: SearchSnippet


class SearchHitsResponse(ApiModel):
    total: int
    took_ms: float
    results: list[SearchHit]


def collection_response(collection: Collection) -> CollectionResponse:
    return CollectionResponse(id=collection.id, root=collection.root)


def job_response(status: JobStatus) -> JobResponse:
    return JobResponse(
        id=status.id,
        state=status.state,
        total=status.total,
        done=status.done,
        skipped=status.skipped,
        failed=status.failed,
        errors=list(status.errors),
    )


def issue_response(issue: FileIssue) -> IssueResponse:
    return IssueResponse(path=issue.path, kind=issue.kind, message=issue.message)


def job_report_response(status: JobStatus) -> JobReportResponse:
    return JobReportResponse(
        id=status.id,
        state=status.state,
        finished=status.finished,
        collection_id=status.collection_id,
        full=status.full,
        total=status.total,
        done=status.done,
        skipped=status.skipped,
        failed=status.failed,
        indexed=status.indexed,
        relinked=status.relinked,
        duplicates=status.duplicates,
        unsupported=status.unsupported,
        removed=status.removed,
        documents_deleted=status.documents_deleted,
        complete=status.complete,
        current=status.current,
        errors=list(status.errors),
        issues=[issue_response(issue) for issue in status.issues],
        created_at=status.created_at,
        finished_at=status.finished_at,
    )


def search_hit(result: SearchResult) -> SearchHit:
    return SearchHit(
        document_id=result.document_id,
        document_name=result.document_name,
        document_title=result.document_title,
        paths=list(result.paths),
        file_type=_file_type(result.file_type),
        unit_kind=_unit_kind(result.unit_kind),
        unit_number=result.unit_number,
        section=result.section,
        score=result.score,
        snippet=SearchSnippet(
            text=result.snippet.text,
            highlights=[(start, end) for start, end in result.snippet.highlights],
            field=_snippet_field(result.snippet.field),
        ),
        explanation=[
            Explanation(term=t.term, idf=t.idf, weighted_tf=t.weighted_tf, score=t.score)
            for t in result.explanation
        ],
    )


def search_response(page: SearchPage) -> SearchHitsResponse:
    return SearchHitsResponse(
        total=page.total,
        took_ms=page.took_ms,
        results=[search_hit(result) for result in page.results],
    )


def document_name(document: DocumentRecord, paths: list[str]) -> str:
    """The file name of the first linked path, as in search results."""
    return PurePosixPath(paths[0]).name if paths else document.title


def document_response(
    document: DocumentRecord, paths: list[str], unit_count: int
) -> DocumentResponse:
    return DocumentResponse(
        document_id=document.id,
        document_name=document_name(document, paths),
        paths=list(paths),
        file_type=_file_type(document.file_type),
        metadata=dict(document.metadata),
        unit_count=unit_count,
    )


def unit_text(fields: dict[FieldName, str]) -> str:
    """Title, body and notes, non-empty ones only, separated by blank lines."""
    return "\n\n".join(fields[name] for name in UNIT_TEXT_FIELDS if fields.get(name))


_FILE_TYPES: dict[str, FileType] = {"pdf": "pdf", "pptx": "pptx"}
_UNIT_KINDS: dict[str, UnitKind] = {"page": "page", "slide": "slide"}


def _file_type(value: str) -> FileType:
    try:
        return _FILE_TYPES[value]
    except KeyError:
        raise ValueError(f"unexpected file type in the index: {value!r}") from None


def _unit_kind(value: str) -> UnitKind:
    try:
        return _UNIT_KINDS[value]
    except KeyError:
        raise ValueError(f"unexpected unit kind in the index: {value!r}") from None


def _snippet_field(value: FieldName | None) -> SnippetField | None:
    if value is None or value == "title" or value == "body" or value == "notes":
        return value
    raise ValueError(f"unexpected snippet field: {value!r}")
