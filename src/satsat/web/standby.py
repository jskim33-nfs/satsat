"""AI 모델 대기 시간 (관리 화면에서 바꿈): 마지막으로 쓴 뒤 모델을 메모리에 얼마나 둘지.

짧으면 GPU·메모리를 빨리 돌려주지만, 그 뒤 첫 질문은 모델을 다시 올리느라 10~20초 걸린다.
길게(또는 계속) 두면 늘 빠르지만 그동안 GPU 메모리 약 24GB를 차지한다 (D-36·D-39).
답변 모델(Ollama)·질문 임베딩(Ollama, CPU)·음성 인식(Whisper)에 함께 적용한다.
값은 암호화 DB에 두어 서버를 다시 켜도 유지된다.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Any

import sqlcipher3

DEFAULT = "5m"
# (Ollama keep_alive 값, 화면 이름, 음성 인식 모델을 내릴 때까지 초 — 0이면 내리지 않음)
CHOICES: dict[str, tuple[str, int]] = {
    "5m": ("5분 (기본)", 600),  # 음성 인식은 원래 10분 (첫 회 약 4초라 조금 길게)
    "30m": ("30분", 1800),
    "1h": ("1시간", 3600),
    "4h": ("4시간", 4 * 3600),
    "-1": ("서버가 켜져 있는 동안 계속", 0),
}

_SCHEMA = "CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
_KEY = "model_keep_alive"


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    with conn:
        conn.execute(_SCHEMA)


def get(conn: sqlcipher3.Connection) -> str:
    ensure_schema(conn)
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (_KEY,)).fetchone()
    return row[0] if row and row[0] in CHOICES else DEFAULT


def put(conn: sqlcipher3.Connection, value: str) -> None:
    if value not in CHOICES:
        raise ValueError("알 수 없는 대기 시간입니다.")
    ensure_schema(conn)
    with conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (_KEY, value),
        )


def apply(value: str, *, chat: Any = None, embedder: Any = None, stt: Any = None) -> None:
    """모델 어댑터에 대기 시간을 건다 (어댑터에 그 설정이 없으면 건너뜀)."""
    keep = None if value == DEFAULT else value  # 기본이면 Ollama 기본(5분)에 맡긴다
    if chat is not None and hasattr(chat, "keep_alive"):
        chat.keep_alive = keep
    if embedder is not None and hasattr(embedder, "query_keep_alive"):
        embedder.query_keep_alive = keep
    if stt is not None and hasattr(stt, "idle_unload_seconds"):
        stt.idle_unload_seconds = CHOICES[value][1]


def warm_in_background(*, chat: Any = None, embedder: Any = None) -> None:
    """모델을 미리 올려 둔다 (대기 시간을 길게 했을 때 첫 질문도 빠르게). 실패해도 무시 —
    Ollama가 아직 안 떴으면 첫 질문 때 평소처럼 올린다."""

    def run() -> None:
        for fn in (getattr(chat, "warm", None), getattr(embedder, "warm_query", None)):
            if fn is None:
                continue
            with contextlib.suppress(Exception):  # 미리 올리기는 덤 — 실패해도 첫 질문 때 올린다
                fn()

    threading.Thread(target=run, daemon=True).start()


CHECK_SECONDS = 120


def keep_warm_forever(
    *, chat: Any = None, embedder: Any = None, interval: float = CHECK_SECONDS
) -> threading.Event:
    """대기 시간이 '계속'(-1)이면 주기적으로 답변 모델이 올라가 있는지 보고, 없으면 다시 올린다.

    Ollama가 자동 업데이트·재시작되면 올려 둔 모델이 사라진다(2026-12-10) — 그 뒤 첫 질문이
    10~20초 기다리지 않게. 돌려준 Event를 set하면 멈춘다(테스트용)."""
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(interval):
            if getattr(chat, "keep_alive", None) != "-1" or not hasattr(chat, "is_loaded"):
                continue
            with contextlib.suppress(Exception):  # Ollama가 꺼져 있으면 다음 회차에
                if not chat.is_loaded():
                    for fn in (chat.warm, getattr(embedder, "warm_query", None)):
                        if fn is not None:
                            fn()

    threading.Thread(target=loop, daemon=True, name="satsat-keep-warm").start()
    return stop
