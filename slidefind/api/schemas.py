from typing import Literal

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CollectionCreate(ApiModel):
    root: str


class CollectionResponse(ApiModel):
    id: int
    root: str


class JobResponse(ApiModel):
    id: int
    state: str
    total: int
    done: int
    skipped: int
    failed: int
    errors: list[str]


class ErrorDetail(ApiModel):
    code: str
    message: str


class ErrorResponse(ApiModel):
    error: ErrorDetail


class Snippet(ApiModel):
    text: str
    highlights: list[tuple[int, int]]


class Explanation(ApiModel):
    term: str
    idf: float
    weighted_tf: float
    score: float


class SearchResult(ApiModel):
    document_id: int
    document_name: str
    paths: list[str]
    file_type: Literal["pdf", "pptx"]
    unit_kind: Literal["page", "slide"]
    unit_number: int
    section: str
    score: float
    snippet: Snippet
    explanation: list[Explanation]


class SearchResponse(ApiModel):
    total: int
    took_ms: float
    results: list[SearchResult]


class DocumentResponse(ApiModel):
    document_id: int
    document_name: str
    paths: list[str]
    file_type: Literal["pdf", "pptx"]
    metadata: dict[str, str]
    unit_count: int


class UnitResponse(ApiModel):
    document_id: int
    unit_kind: Literal["page", "slide"]
    unit_number: int
    text: str
