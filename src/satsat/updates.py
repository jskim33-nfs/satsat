"""자료 갱신 실행 기록 (매일 밤 자동 + 관리 화면 버튼, D-29).

갱신 = 변환·추출(index) → OCR → 그림 설명 → 임베딩 (→ 팩의 외부 자료 동기화).
각 단계는 바뀐 것만 처리하고 이어서 할 수 있다.
- 한 번에 하나만: 실행 중인 기록의 프로세스가 살아 있으면 새로 시작하지 않는다.
  죽은 프로세스의 '실행 중' 기록은 '중단'으로 정리한다 (CLAUDE.md: 소유 프로세스 확인 후 정리).
- 기록은 암호화 DB에만. 단계 이름·시각·숫자·오류 종류만 남긴다 (원문·파일 이름 없음).
- 웹 서버는 끝난 갱신이 생기면 색인을 다시 읽어 바꿔 끼운다 (재시작 불필요).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import sqlcipher3

from satsat.store.workdir import pid_alive

STAGES = ("index", "ocr", "figures", "embed", "sources")
STAGE_LABELS = {
    "index": "변환·추출",
    "ocr": "OCR",
    "figures": "그림 설명",
    "embed": "임베딩",
    "sources": "외부 자료",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS update_runs (
    id          INTEGER PRIMARY KEY,
    trigger     TEXT NOT NULL,              -- schedule | button | manual
    pid         INTEGER NOT NULL,
    started_at  REAL NOT NULL,
    finished_at REAL,
    status      TEXT NOT NULL,              -- running | done | failed | stopped
    stage       TEXT,                       -- 지금 하는 단계 (running일 때)
    steps       TEXT NOT NULL DEFAULT '[]'  -- [{stage, ok, seconds, error}]
);
"""


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    conn.executescript(SCHEMA)


@dataclass(frozen=True)
class Run:
    id: int
    trigger: str
    pid: int
    started_at: float
    finished_at: float | None
    status: str
    stage: str | None
    steps: list[dict]

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "trigger": self.trigger,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status,
            "stage": self.stage,
            "stage_label": STAGE_LABELS.get(self.stage or "", ""),
            "steps": [s | {"label": STAGE_LABELS.get(s["stage"], s["stage"])} for s in self.steps],
        }


_COLS = "id, trigger, pid, started_at, finished_at, status, stage, steps"


def _run(row: tuple) -> Run:
    return Run(*row[:7], json.loads(row[7]))


def current(conn: sqlcipher3.Connection) -> Run | None:
    """실행 중인 갱신. 프로세스가 죽은 '실행 중' 기록은 '중단'으로 정리한다."""
    ensure_schema(conn)
    alive = None
    for row in conn.execute(f"SELECT {_COLS} FROM update_runs WHERE status='running'").fetchall():
        run = _run(row)
        if pid_alive(run.pid):
            alive = run
        else:
            with conn:
                conn.execute(
                    "UPDATE update_runs SET status='stopped', finished_at=?, stage=NULL WHERE id=?",
                    (time.time(), run.id),
                )
    return alive


def start(conn: sqlcipher3.Connection, trigger: str, pid: int | None = None) -> int | None:
    """새 갱신 기록. 다른 갱신이 실행 중이면 None."""
    if current(conn) is not None:
        return None
    conn.execute("BEGIN IMMEDIATE")  # 두 프로세스가 동시에 시작하지 못하게
    try:
        busy = conn.execute("SELECT 1 FROM update_runs WHERE status='running'").fetchone()
        if busy:
            conn.execute("ROLLBACK")
            return None
        cur = conn.execute(
            "INSERT INTO update_runs(trigger, pid, started_at, status) VALUES (?,?,?, 'running')",
            (trigger, pid or os.getpid(), time.time()),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return int(cur.lastrowid)


def _set(conn: sqlcipher3.Connection, run_id: int, **values: object) -> None:
    cols = ", ".join(f"{k}=?" for k in values)
    with conn:
        conn.execute(f"UPDATE update_runs SET {cols} WHERE id=?", (*values.values(), run_id))


def recent(conn: sqlcipher3.Connection, n: int = 10) -> list[Run]:
    ensure_schema(conn)
    rows = conn.execute(f"SELECT {_COLS} FROM update_runs ORDER BY id DESC LIMIT ?", (n,))
    return [_run(r) for r in rows.fetchall()]


def last_finished_id(conn: sqlcipher3.Connection) -> int:
    """끝난(성공·실패) 갱신 중 가장 최근 id. 웹 서버가 색인을 다시 읽을지 판단하는 데 쓴다."""
    ensure_schema(conn)
    row = conn.execute(
        "SELECT MAX(id) FROM update_runs WHERE status IN ('done', 'failed')"
    ).fetchone()
    return int(row[0] or 0)


Step = tuple[str, Callable[[], None]]


def run_steps(
    conn: sqlcipher3.Connection,
    run_id: int,
    steps: Sequence[Step],
    *,
    should_stop: Callable[[], bool] = lambda: False,
) -> bool:
    """단계를 차례로 실행하고 기록한다. 한 단계가 실패해도 다음 단계는 한다 (바뀐 것만 처리하므로
    다음 실행에서 이어진다). 모두 성공하면 True."""
    done: list[dict] = []
    ok_all = True
    for stage, fn in steps:
        if should_stop():
            break
        _set(conn, run_id, stage=stage)
        t0 = time.perf_counter()
        error = ""
        try:
            fn()
            ok = True
        except SystemExit as e:  # 운영 명령은 오류를 sys.exit(메시지)로 알린다
            ok = e.code in (None, 0)
            error = "" if ok else "중단(오류)"
        except Exception as e:  # 단계 하나의 오류로 전체를 멈추지 않는다 — 종류만 기록
            ok = False
            error = type(e).__name__
        ok_all &= ok
        done.append({"stage": stage, "ok": ok, "seconds": round(time.perf_counter() - t0, 1),
                     "error": error})  # fmt: skip
        _set(conn, run_id, steps=json.dumps(done, ensure_ascii=False))
    stopped = should_stop()
    status = "stopped" if stopped else ("done" if ok_all else "failed")
    _set(conn, run_id, status=status, stage=None, finished_at=time.time())
    return ok_all and not stopped
