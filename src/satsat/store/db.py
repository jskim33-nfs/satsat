"""SQLCipher 메타 DB (파일 전체 암호화).

임시 테이블·정렬용 임시 파일도 평문으로 남지 않도록 temp_store=MEMORY.
"""

from __future__ import annotations

from pathlib import Path

import sqlcipher3

from satsat.security.keys import derive_key


class DatabaseKeyError(RuntimeError):
    """DB 키가 맞지 않거나 암호화 DB가 아닐 때."""


def connect(path: Path, master_key: bytes) -> sqlcipher3.Connection:
    """암호화 DB에 연결한다. 키가 틀리면 DatabaseKeyError."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlcipher3.connect(str(path), check_same_thread=False)
    raw = derive_key(master_key, "metadata-db").hex()
    conn.execute(f"PRAGMA key = \"x'{raw}'\"")
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlcipher3.DatabaseError as e:
        conn.close()
        raise DatabaseKeyError("DB를 열 수 없습니다 (키 불일치 또는 손상).") from e
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn
