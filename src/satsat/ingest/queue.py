"""재개 가능한 작업 큐 (ARCHITECTURE 5절 2단계).

files.status가 곧 작업 상태다. 프로세스가 죽으면 'running'이 남는데,
다음 시작 때 recover()가 'pending'으로 되돌려 이어서 처리한다.
한 파일의 실패가 전체를 멈추지 않는다.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import sqlcipher3

MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class FileJob:
    id: int
    path: Path
    format: str
    sha256: str
    flags: tuple[str, ...]
    content_version: int
    attempt: int


@dataclass
class RunReport:
    done: int = 0
    failed: int = 0
    retried: int = 0


def recover(conn: sqlcipher3.Connection) -> int:
    """비정상 종료로 'running'에 남은 작업을 되돌린다. 시도 횟수를 넘긴 작업은 실패 확정."""
    with conn:
        exhausted = conn.execute(
            "UPDATE files SET status='failed', error='처리 중 반복 중단(시도 횟수 초과)', "
            "updated_at=? WHERE status='running' AND attempts>=?",
            (time.time(), MAX_ATTEMPTS),
        ).rowcount
        revived = conn.execute(
            "UPDATE files SET status='pending', updated_at=? WHERE status='running'",
            (time.time(),),
        ).rowcount
    return revived + exhausted


def claim_next(conn: sqlcipher3.Connection) -> FileJob | None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id, source_root, rel_path, format, sha256, flags, content_version, attempts "
            "FROM files WHERE status='pending' ORDER BY id LIMIT 1"
        ).fetchone()
        if row is None:
            conn.execute("COMMIT")
            return None
        conn.execute(
            "UPDATE files SET status='running', attempts=attempts+1, updated_at=? WHERE id=?",
            (time.time(), row[0]),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return FileJob(
        id=row[0],
        path=Path(row[1]) / row[2],
        format=row[3],
        sha256=row[4],
        flags=tuple(json.loads(row[5])),
        content_version=row[6],
        attempt=row[7] + 1,
    )


def mark_done(conn: sqlcipher3.Connection, job: FileJob) -> None:
    with conn:
        conn.execute(
            "UPDATE files SET status='done', error=NULL, updated_at=? "
            "WHERE id=? AND status='running'",
            (time.time(), job.id),
        )


def mark_failed(conn: sqlcipher3.Connection, job: FileJob, reason: str, *, retry: bool) -> None:
    """retry=True이고 시도 횟수가 남았으면 다시 대기열로, 아니면 실패 확정."""
    status = "pending" if retry and job.attempt < MAX_ATTEMPTS else "failed"
    with conn:
        conn.execute(
            "UPDATE files SET status=?, error=?, updated_at=? WHERE id=? AND status='running'",
            (status, reason[:300], time.time(), job.id),
        )


class PermanentError(Exception):
    """재시도해도 소용없는 실패 (암호·DRM 문서, 손상 파일 등)."""


def process_pending(
    conn: sqlcipher3.Connection,
    handler: Callable[[FileJob], None],
    *,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[FileJob, str], None] | None = None,
) -> RunReport:
    """대기 작업을 하나씩 처리한다. 오류 사유에는 예외 종류와 우리 코드의 메시지만 남긴다."""
    recover(conn)
    report = RunReport()
    while not should_stop():
        job = claim_next(conn)
        if job is None:
            break
        try:
            handler(job)
        except PermanentError as e:
            mark_failed(conn, job, f"{type(e).__name__}: {e}", retry=False)
            report.failed += 1
            outcome = "failed"
        except Exception as e:  # noqa: BLE001 - 한 파일 실패가 전체를 멈추지 않게
            retry = job.attempt < MAX_ATTEMPTS
            mark_failed(conn, job, type(e).__name__, retry=retry)
            if retry:
                report.retried += 1
                outcome = "retry"
            else:
                report.failed += 1
                outcome = "failed"
        else:
            mark_done(conn, job)
            report.done += 1
            outcome = "done"
        if on_progress:
            on_progress(job, outcome)
    return report
