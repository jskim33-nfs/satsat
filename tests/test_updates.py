"""자료 갱신 기록: 한 번에 하나, 죽은 실행 정리, 단계 실패해도 다음 단계, 끝난 갱신 id."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from satsat import updates
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

DEAD_PID = 2**31 - 7  # 있을 수 없는 프로세스 번호


@pytest.fixture
def conn(tmp_path: Path):
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    c = storage.connect()
    yield c
    c.close()


def test_one_at_a_time_and_dead_run_is_cleaned(conn) -> None:
    first = updates.start(conn, "button")
    assert first and updates.start(conn, "schedule") is None  # 실행 중(이 프로세스 살아 있음)
    assert updates.current(conn).id == first
    conn.execute("UPDATE update_runs SET pid=? WHERE id=?", (DEAD_PID, first))
    conn.commit()
    assert updates.current(conn) is None  # 죽은 프로세스 → '중단'으로 정리
    assert updates.recent(conn)[0].status == "stopped"
    assert updates.start(conn, "schedule") is not None


def test_steps_continue_after_failure_and_are_recorded(conn) -> None:
    ran = []

    def fail_exit() -> None:
        ran.append("ocr")
        raise SystemExit("모델 서버가 꺼져 있습니다")

    def boom() -> None:
        ran.append("figures")
        raise RuntimeError("합성 오류")

    run_id = updates.start(conn, "manual")
    ok = updates.run_steps(conn, run_id, [
        ("index", lambda: ran.append("index")),
        ("ocr", fail_exit),
        ("figures", boom),
        ("embed", lambda: ran.append("embed")),
    ])  # fmt: skip
    assert not ok and ran == ["index", "ocr", "figures", "embed"]
    run = updates.recent(conn)[0]
    assert run.status == "failed" and run.stage is None and run.finished_at
    assert [(s["stage"], s["ok"], s["error"]) for s in run.steps] == [
        ("index", True, ""), ("ocr", False, "중단(오류)"),
        ("figures", False, "RuntimeError"), ("embed", True, ""),
    ]  # fmt: skip
    assert "합성" not in json.dumps(run.to_json(), ensure_ascii=False)  # 오류 문구는 남기지 않음
    assert updates.last_finished_id(conn) == run_id


def test_success_and_last_finished(conn) -> None:
    assert updates.last_finished_id(conn) == 0
    run_id = updates.start(conn, "schedule")
    assert updates.last_finished_id(conn) == 0  # 실행 중인 것은 아직 아님
    assert updates.run_steps(conn, run_id, [("index", lambda: None)])
    assert updates.recent(conn)[0].status == "done"
    assert updates.last_finished_id(conn) == run_id
