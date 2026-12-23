"""HTTP routes under ``/api``. A thin layer: validation and error mapping only.

Collections, documents and units come from the B3 Repository, indexing jobs
from the B5 JobManager, and search from the B6 SearchService. No SQL,
parsing, ranking or query processing happens here.
"""

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from fastapi import Path as PathParam
from fastapi.responses import FileResponse

from slidefind import __version__
from slidefind.index import AlreadyExistsError
from slidefind.indexing import JobConflictError, JobStatus, RootUnavailableError, resolve_root
from slidefind.search import DEFAULT_LIMIT, MAX_LIMIT, MAX_QUERY_LENGTH, QueryTooLongError

from .dependencies import ServicesDep
from .errors import ApiError, error_responses
from .responses import (
    HealthResponse,
    JobReportResponse,
    SearchHitsResponse,
    collection_response,
    document_response,
    job_report_response,
    job_response,
    search_response,
    unit_text,
)
from .schemas import (
    CollectionCreate,
    CollectionResponse,
    DocumentResponse,
    JobResponse,
    UnitResponse,
)
from .sources import MEDIA_TYPES, SourceFileResponse, find_source

API_PREFIX = "/api"
MAX_ROOT_LENGTH = 4096
MAX_NAME_FILTER_LENGTH = 500

router = APIRouter(prefix=API_PREFIX)

Id = Annotated[int, PathParam(ge=1)]


# --- health ----------------------------------------------------------------------


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["health"],
    summary="Check that the API is running",
    description="Answers without touching the database or the job manager.",
)
def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__)


# --- collections -------------------------------------------------------------------


def _validated_root(root: str) -> str:
    """The resolved, absolute folder path to register. Raises ApiError."""
    if not root.strip():
        raise ApiError(422, "invalid_request", "root must not be empty")
    if len(root) > MAX_ROOT_LENGTH:
        raise ApiError(422, "invalid_request", f"root is longer than {MAX_ROOT_LENGTH} characters")
    if "\x00" in root:
        raise ApiError(400, "invalid_root", "root contains a NUL character")
    if not Path(root).is_absolute():
        raise ApiError(400, "invalid_root", "root must be an absolute folder path")
    try:
        return str(resolve_root(root))
    except RootUnavailableError as exc:
        raise ApiError(400, "invalid_root", str(exc)) from exc
    except ValueError as exc:  # paths the OS cannot represent
        raise ApiError(400, "invalid_root", f"root is not a valid path: {exc}") from exc


@router.get(
    "/collections",
    response_model=list[CollectionResponse],
    tags=["collections"],
    summary="List registered folders",
    responses=error_responses(500),
)
def list_collections(services: ServicesDep) -> list[CollectionResponse]:
    with services.open_store() as store:
        return [collection_response(c) for c in store.repository.list_collections()]


@router.post(
    "/collections",
    response_model=CollectionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["collections"],
    summary="Register a folder",
    description=(
        "`root` must be an absolute path to an existing folder. It is stored resolved "
        "(absolute, symlinks followed), so two spellings of one folder are one collection. "
        "Registering does not start indexing."
    ),
    responses=error_responses(400, 403, 409, 422, 500),
)
def create_collection(
    body: CollectionCreate, response: Response, services: ServicesDep
) -> CollectionResponse:
    root = _validated_root(body.root)
    with services.open_store() as store:
        existing = store.repository.find_collection(root)
        if existing is not None:
            raise ApiError(
                409, "already_registered", f"this folder is already collection {existing.id}"
            )
        try:
            collection = store.repository.add_collection(root)
        except AlreadyExistsError as exc:  # registered concurrently
            raise ApiError(409, "already_registered", "this folder is already registered") from exc
    response.headers["Location"] = f"{API_PREFIX}/collections/{collection.id}"
    return collection_response(collection)


@router.get(
    "/collections/{collection_id}",
    response_model=CollectionResponse,
    tags=["collections"],
    summary="Get one collection",
    responses=error_responses(404, 422, 500),
)
def get_collection(collection_id: Id, services: ServicesDep) -> CollectionResponse:
    with services.open_store() as store:
        return collection_response(store.repository.get_collection(collection_id))


# --- indexing jobs -----------------------------------------------------------------


@router.post(
    "/collections/{collection_id}/index",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["indexing"],
    summary="Start indexing a collection",
    description=(
        "Starts a background job and returns at once; poll `GET /api/jobs/{id}`. "
        "Indexing is incremental unless `full=true`, which re-parses every file. "
        "Only one job runs at a time across all collections."
    ),
    responses=error_responses(403, 404, 409, 422, 500),
)
def start_indexing(
    collection_id: Id,
    response: Response,
    services: ServicesDep,
    full: Annotated[bool, Query(description="Re-parse every file")] = False,
) -> JobResponse:
    with services.open_store() as store:
        collection = store.repository.get_collection(collection_id)
    try:
        resolve_root(collection.root)
    except (RootUnavailableError, ValueError) as exc:
        raise ApiError(
            409, "root_unavailable", f"collection {collection_id} folder is not available"
        ) from exc
    try:
        job = services.jobs.start(collection_id, full=full)
    except JobConflictError as exc:
        raise ApiError(409, "job_conflict", str(exc)) from exc
    response.headers["Location"] = f"{API_PREFIX}/jobs/{job.id}"
    return job_response(job)


def _job_status(services: ServicesDep, job_id: int) -> JobStatus:
    try:
        return services.jobs.get(job_id)
    except KeyError as exc:
        raise ApiError(404, "not_found", f"job {job_id} does not exist") from exc


@router.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    tags=["indexing"],
    summary="Job state and progress",
    description=(
        "`state` is `pending`, `running`, `completed` or `failed`. `total` is 0 until the "
        "folder scan finishes. Jobs are kept in memory and lost on restart."
    ),
    responses=error_responses(404, 422),
)
def get_job(job_id: Id, services: ServicesDep) -> JobResponse:
    return job_response(_job_status(services, job_id))


@router.get(
    "/jobs/{job_id}/report",
    response_model=JobReportResponse,
    tags=["indexing"],
    summary="Detailed job report",
    description=(
        "Every counter, the file being processed and every issue found. "
        "The report is final once `finished` is true."
    ),
    responses=error_responses(404, 422),
)
def get_job_report(job_id: Id, services: ServicesDep) -> JobReportResponse:
    return job_report_response(_job_status(services, job_id))


# --- search ------------------------------------------------------------------------


@router.get(
    "/search",
    response_model=SearchHitsResponse,
    tags=["search"],
    summary="Ranked page and slide results",
    description=(
        "Bare terms are OR-combined and matched by stem; quoted phrases are required and "
        "matched word for word within one field. `type` and `name` filter after ranking and "
        "never change scores. A query with nothing searchable returns an empty page."
    ),
    responses=error_responses(400, 404, 422, 500),
)
def search(
    services: ServicesDep,
    collection_id: Annotated[int, Query(ge=1)],
    q: Annotated[str, Query(description=f"Query text, at most {MAX_QUERY_LENGTH} characters")],
    file_type: Annotated[Literal["pdf", "pptx"] | None, Query(alias="type")] = None,
    name: Annotated[
        str | None,
        Query(max_length=MAX_NAME_FILTER_LENGTH, description="Keep paths containing this text"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SearchHitsResponse:
    with services.open_store() as store:
        try:
            page = services.search_service(store).search(
                collection_id, q, file_type=file_type, name=name, limit=limit, offset=offset
            )
        except QueryTooLongError as exc:
            raise ApiError(400, "query_too_long", str(exc)) from exc
        # B6's other ValueErrors (limit, offset, type) cannot happen: the query
        # parameters above enforce the same ranges. Anything else is a server
        # error and is not reported as the client's fault.
    return search_response(page)


# --- documents ---------------------------------------------------------------------


@router.get(
    "/documents/{document_id}",
    response_model=DocumentResponse,
    tags=["documents"],
    summary="Document metadata, paths and unit count",
    responses=error_responses(404, 422, 500),
)
def get_document(document_id: Id, services: ServicesDep) -> DocumentResponse:
    with services.open_store() as store, store.snapshot():
        document = store.repository.get_document(document_id)
        paths = store.repository.document_paths([document_id])[document_id]
        count = store.repository.count_units(document_id)
    return document_response(document, paths, count)


@router.get(
    "/documents/{document_id}/units/{unit_number}",
    response_model=UnitResponse,
    tags=["documents"],
    summary="Text of one page or slide",
    description="Title, body and speaker notes, separated by blank lines. Plain text.",
    responses=error_responses(404, 422, 500),
)
def get_unit(document_id: Id, unit_number: Id, services: ServicesDep) -> UnitResponse:
    with services.open_store() as store, store.snapshot():
        store.repository.get_document(document_id)  # NotFoundError if unknown
        unit = store.repository.find_unit(document_id, unit_number)
        if unit is None:
            raise ApiError(
                404, "not_found", f"document {document_id} has no unit {unit_number}"
            )
        fields = store.repository.unit_texts([unit.id]).get(unit.id, {})
    return UnitResponse(
        document_id=document_id,
        unit_kind="slide" if unit.kind == "slide" else "page",
        unit_number=unit.number,
        text=unit_text(fields),
    )


@router.get(
    "/documents/{document_id}/file",
    response_class=FileResponse,
    tags=["documents"],
    summary="The source file",
    description=(
        "Served by document ID only, from a linked path that still resolves inside the "
        "collection folder. PDFs are sent inline (open at `#page=N`), PPTX as a download."
    ),
    responses={
        200: {
            "content": {media: {} for media in MEDIA_TYPES.values()},
            "description": "The file (206 for a valid Range request)",
        },
        **error_responses(400, 404, 416, 422, 500),
    },
)
def get_document_file(document_id: Id, services: ServicesDep) -> FileResponse:
    with services.open_store() as store, store.snapshot():
        document = store.repository.get_document(document_id)
        collection = store.repository.get_collection(document.collection_id)
        paths = store.repository.document_paths([document_id])[document_id]
    source = find_source(collection.root, paths)
    if source is None:
        raise ApiError(
            404, "file_unavailable", f"the source file of document {document_id} is not available"
        )
    return SourceFileResponse(
        source,
        media_type=MEDIA_TYPES.get(document.file_type, "application/octet-stream"),
        filename=source.name,
        content_disposition_type="inline" if document.file_type == "pdf" else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )
