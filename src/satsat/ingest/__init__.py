"""자료 수집: 원본 폴더 탐색, 해시, 변경 감지, 재개 가능한 작업 큐."""

from satsat.ingest.catalog import SyncReport, ensure_schema, sync
from satsat.ingest.formats import SUPPORTED_EXTENSIONS, Detected, detect_format
from satsat.ingest.queue import (
    FileJob,
    PermanentError,
    RunReport,
    claim_next,
    mark_done,
    mark_failed,
    process_pending,
    recover,
)

__all__ = [
    "SUPPORTED_EXTENSIONS", "Detected", "FileJob", "PermanentError", "RunReport", "SyncReport",
    "claim_next", "detect_format", "ensure_schema", "mark_done", "mark_failed",
    "process_pending", "recover", "sync",
]  # fmt: skip
