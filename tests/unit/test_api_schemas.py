import pytest
from pydantic import ValidationError

from slidefind.api.schemas import ErrorResponse, SearchResponse


def test_search_response_matches_specified_shape() -> None:
    payload = {
        "total": 1,
        "took_ms": 0.0,
        "results": [
            {
                "document_id": 3,
                "document_name": "graphs.pptx",
                "paths": ["C:/documents/graphs.pptx"],
                "file_type": "pptx",
                "unit_kind": "slide",
                "unit_number": 12,
                "section": "Dijkstra's algorithm",
                "score": 4.2,
                "snippet": {"text": "Dijkstra", "highlights": [[0, 8]]},
                "explanation": [
                    {
                        "term": "dijkstra",
                        "idf": 2.1,
                        "weighted_tf": 1.4,
                        "score": 1.1,
                    }
                ],
            }
        ],
    }

    assert SearchResponse.model_validate(payload).model_dump(mode="json") == payload


def test_error_response_matches_specified_shape() -> None:
    payload = {"error": {"code": "not_found", "message": "Document not found"}}
    assert ErrorResponse.model_validate(payload).model_dump() == payload


def test_api_models_reject_undeclared_fields() -> None:
    with pytest.raises(ValidationError):
        ErrorResponse.model_validate(
            {
                "error": {
                    "code": "not_found",
                    "message": "Document not found",
                    "detail": "internal data",
                }
            }
        )
