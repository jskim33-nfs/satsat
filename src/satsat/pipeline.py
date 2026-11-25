"""색인 파이프라인: 작업 큐의 파일 하나를 단계별로 처리한다 (변환 → 추출 → 키워드 토큰).

각 단계는 내용 해시 기준으로 캐시되므로 재시작·중복 파일에서 다시 하지 않는다.
메모리 색인(BM25)은 검색 서비스가 시작할 때 `index.load_lexical`로 만든다.
"""

from __future__ import annotations

from collections.abc import Callable

import sqlcipher3

from satsat.convert.pipeline import Converter, convert_job
from satsat.extract.pipeline import ExtractError, extract_job
from satsat.index.lexical import update_tokens
from satsat.index.tokenizer import KoreanTokenizer
from satsat.ingest.queue import FileJob, PermanentError
from satsat.store.storage import Storage


def make_handler(
    storage: Storage,
    conn: sqlcipher3.Connection,
    converters: Converter | None = None,
    tokenizer: KoreanTokenizer | None = None,
) -> Callable[[FileJob], None]:
    """ingest.process_pending에 넘길 핸들러. tokenizer가 없으면 토큰 단계는 건너뛴다."""

    def handle(job: FileJob) -> None:
        convert_job(storage, conn, job, converters)
        try:
            extract_job(storage, conn, job.sha256)
        except ExtractError as e:
            raise PermanentError(str(e)) from e
        if tokenizer is not None:
            update_tokens(conn, tokenizer, sha=job.sha256)

    return handle
