"""외부 자료 레코드 저장·동기화 (암호화 DB 안에만).

`external_records`  커넥터가 준 레코드 (같은 (source, record_id)는 덮어씀)
`external_sync`     커넥터별 마지막 동기화 시각·건수·결과 (관리 화면·검색 패널에 표시)
"""

from __future__ import annotations

import json
import time
from datetime import datetime

import sqlcipher3

from satsat.sources import ExternalRecord, ExternalSource, SecretReader, SourceError, read_secret

_SCHEMA = """
CREATE TABLE IF NOT EXISTS external_records (
    source TEXT NOT NULL,
    record_id TEXT NOT NULL,
    title TEXT NOT NULL,
    published TEXT NOT NULL DEFAULT '',
    fields TEXT NOT NULL,      -- JSON [[이름, 값], ...]
    keys TEXT NOT NULL,        -- JSON [[표기, 가중치], ...]
    url TEXT NOT NULL DEFAULT '',
    synced_at REAL NOT NULL,
    PRIMARY KEY (source, record_id)
);
CREATE TABLE IF NOT EXISTS external_sync (
    source TEXT PRIMARY KEY,
    last_ok REAL,              -- 마지막 성공 시각
    last_try REAL,             -- 마지막 시도 시각
    received INTEGER,          -- 마지막 성공 때 받은 건수
    error TEXT                 -- 마지막 시도가 실패했으면 사유 (짧은 문장)
);
"""


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    with conn:
        conn.executescript(_SCHEMA)


def _upsert(conn: sqlcipher3.Connection, rows: list[ExternalRecord], now: float) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO external_records"
        "(source, record_id, title, published, fields, keys, url, synced_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [
            (
                r.source,
                r.record_id,
                r.title,
                r.published,
                json.dumps([list(f) for f in r.fields], ensure_ascii=False),
                json.dumps([list(k) for k in r.keys], ensure_ascii=False),
                r.url,
                now,
            )  # fmt: skip
            for r in rows
        ],
    )


def sync_source(
    conn: sqlcipher3.Connection,
    src: ExternalSource,
    *,
    full: bool = False,
    secret: SecretReader = read_secret,
    now: float | None = None,
) -> int:
    """커넥터로 받아 저장한다. 받은 건수를 돌려준다. 실패하면 사유를 기록하고 SourceError.

    증분: 마지막 성공 시각을 커넥터에 넘긴다 (커넥터가 그 앞뒤를 다시 받음). full이면 처음부터."""
    ensure_schema(conn)
    now = time.time() if now is None else now
    row = conn.execute("SELECT last_ok FROM external_sync WHERE source=?", (src.name,)).fetchone()
    since = None if full or not row or not row[0] else datetime.fromtimestamp(row[0])
    key = secret(src.secret_name) if src.secret_name else None
    error = None
    received = 0
    try:
        if src.secret_name and not key:
            raise SourceError(f"키({src.secret_name})가 없습니다. .env에 넣어 주세요.")
        batch: list[ExternalRecord] = []
        for r in src.sync(since, key):
            if r.source != src.name or not r.record_id:
                continue
            batch.append(r)
            if len(batch) >= 500:
                with conn:
                    _upsert(conn, batch, now)
                received += len(batch)
                batch = []
        with conn:
            _upsert(conn, batch, now)
        received += len(batch)
    except SourceError as e:
        error = str(e)[:200]
    except Exception as e:  # 네트워크 등 — 키·원문이 섞이지 않게 형식 이름만
        error = f"동기화 오류 ({type(e).__name__})"
    with conn:  # 실패 기록은 블록 밖에서 예외를 던지기 전에 커밋
        if error is None:
            conn.execute(
                "INSERT INTO external_sync(source, last_ok, last_try, received, error) "
                "VALUES (?,?,?,?,NULL) ON CONFLICT(source) DO UPDATE SET "
                "last_ok=excluded.last_ok, last_try=excluded.last_try, "
                "received=excluded.received, error=NULL",
                (src.name, now, now, received),
            )
        else:
            conn.execute(
                "INSERT INTO external_sync(source, last_try, error) VALUES (?,?,?) "
                "ON CONFLICT(source) DO UPDATE SET last_try=excluded.last_try, "
                "error=excluded.error",
                (src.name, now, error),
            )
    if error is not None:
        raise SourceError(error)
    return received


def status(conn: sqlcipher3.Connection, name: str) -> dict:
    """관리 화면용: 레코드 수, 마지막 성공·시도 시각, 오류."""
    ensure_schema(conn)
    count = conn.execute(
        "SELECT COUNT(*), MAX(published) FROM external_records WHERE source=?", (name,)
    ).fetchone()
    row = conn.execute(
        "SELECT last_ok, last_try, received, error FROM external_sync WHERE source=?", (name,)
    ).fetchone()
    last_ok, last_try, received, error = row or (None, None, None, None)
    return {
        "records": int(count[0] or 0),
        "latest_published": count[1] or "",
        "last_ok": last_ok,
        "last_try": last_try,
        "received": received,
        "error": error,
    }


def load_records(conn: sqlcipher3.Connection, name: str) -> list[ExternalRecord]:
    ensure_schema(conn)
    rows = conn.execute(
        "SELECT record_id, title, published, fields, keys, url FROM external_records "
        "WHERE source=?",
        (name,),
    ).fetchall()
    return [
        ExternalRecord(
            name,
            rid,
            title,
            pub,
            tuple((str(a), str(b)) for a, b in json.loads(fields)),
            tuple((str(a), float(b)) for a, b in json.loads(keys)),
            url,
        )  # fmt: skip
        for rid, title, pub, fields, keys, url in rows
    ]
