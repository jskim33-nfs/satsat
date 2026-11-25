"""형식별 문서 → PDF → 페이지 이미지 변환과 품질 검사."""

from satsat.convert.office import ConvertError, EngineResult, ProtectedDocumentError
from satsat.convert.pipeline import (
    ENGINE_CHAINS,
    RENDER_VERSION,
    Converters,
    ConvertOutcome,
    FailureRow,
    QualityRow,
    check_page_count,
    convert_job,
    ensure_schema,
    list_failures,
    list_quality_issues,
    make_handler,
)

__all__ = [
    "ENGINE_CHAINS", "RENDER_VERSION", "ConvertError", "ConvertOutcome", "Converters",
    "EngineResult", "FailureRow", "ProtectedDocumentError", "QualityRow", "check_page_count",
    "convert_job", "ensure_schema", "list_failures", "list_quality_issues", "make_handler",
]  # fmt: skip
