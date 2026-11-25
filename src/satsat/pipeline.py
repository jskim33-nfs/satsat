"""색인 파이프라인: 작업 큐의 파일 하나를 단계별로 처리한다 (변환 → 추출 → …색인)."""

from __future__ import annotations

from collections.abc import Callable

import sqlcipher3

from satsat.convert.pipeline import Converter, convert_job
from satsat.extract.pipeline import ExtractError, extract_job
from satsat.ingest.queue import FileJob, PermanentError
from satsat.store.storage import Storage


def make_handler(
    storage: Storage, conn: sqlcipher3.Connection, converters: Converter | None = None
) -> Callable[[FileJob], None]:
    """ingest.process_pending에 넘길 핸들러. 각 단계는 내용 해시 기준으로 캐시된다."""

    def handle(job: FileJob) -> None:
        convert_job(storage, conn, job, converters)
        try:
            extract_job(storage, conn, job.sha256)
        except ExtractError as e:
            raise PermanentError(str(e)) from e

    return handle
