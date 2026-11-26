"""색인 파이프라인: 작업 큐의 파일 하나를 단계별로 처리한다 (변환 → 추출 → 키워드 토큰).

각 단계는 내용 해시 기준으로 캐시되므로 재시작·중복 파일에서 다시 하지 않는다.
메모리 색인(BM25)은 검색 서비스가 시작할 때 `index.load_lexical`로 만든다.
"""

from __future__ import annotations

from collections.abc import Callable

import sqlcipher3

from satsat.convert.pipeline import Converter, convert_job
from satsat.extract.pipeline import EXTRACT_VERSION, ExtractError, extract_job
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


def reextract_stale(
    storage: Storage,
    conn: sqlcipher3.Connection,
    tokenizer: KoreanTokenizer,
    *,
    should_stop: Callable[[], bool] = lambda: False,
) -> tuple[int, int]:
    """추출 규칙(EXTRACT_VERSION)이 바뀐 뒤, 예전 버전으로 추출된 색인 문서만 다시 추출한다.

    변환 결과는 그대로 쓰고 추출·토큰만 다시 한다. (다시 추출한 문서 수, 실패 수)
    벡터는 청크 내용이 바뀐 문서만 `cli embed`가 다시 만든다.
    """
    shas = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT f.sha256 FROM files f JOIN extractions e ON e.sha256 = f.sha256 "
            "WHERE f.status = 'done' AND e.extract_version != ? ORDER BY f.sha256",
            (EXTRACT_VERSION,),
        )
    ]
    done = failed = 0
    for sha in shas:
        if should_stop():
            break
        try:
            extract_job(storage, conn, sha)
        except ExtractError:
            failed += 1  # 변환 결과가 없거나 깨짐 — 예전 추출 결과를 그대로 둔다
            continue
        update_tokens(conn, tokenizer, sha=sha)
        done += 1
    return done, failed
