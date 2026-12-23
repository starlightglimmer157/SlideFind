"""Incremental indexing: scan a folder, detect changes, parse, index, clean up.

Coordinates parsing (B1), analysis (B2) and index storage (B3). Runs no SQL
and computes no scores.
"""

from .jobs import JobConflictError, JobManager, JobState, JobStatus
from .pipeline import Indexer, IndexReport, file_sha256, index_collection
from .scanner import (
    FileIssue,
    IndexingError,
    RootUnavailableError,
    ScannedFile,
    ScanResult,
    resolve_root,
    scan_folder,
)

__all__ = [
    "FileIssue",
    "IndexReport",
    "Indexer",
    "IndexingError",
    "JobConflictError",
    "JobManager",
    "JobState",
    "JobStatus",
    "RootUnavailableError",
    "ScanResult",
    "ScannedFile",
    "file_sha256",
    "index_collection",
    "resolve_root",
    "scan_folder",
]
