"""계정·세션·로그인 제한·감사 로그 (SECURITY.md 3·5절). 웹 프레임워크와 무관.

- 계정은 사전 발급만(회원가입 없음). 비밀번호는 argon2id 해시.
- 세션: 무작위 토큰(쿠키) — DB에는 토큰의 SHA-256만 저장. 유휴 30분·최대 8시간.
- 로그인 실패: 계정·IP별로 15분 안에 5회 실패하면 15분 잠금.
- 감사 로그는 암호화 DB에 남긴다 (질의어 포함). 애플리케이션 로그에는 남기지 않는다.
- 서비스 토큰(D-45): 다른 프로그램(PREP 등)이 API를 부를 때. 무작위 토큰, DB에는 SHA-256만.
  요청한 실제 사용자를 함께 받아 감사 로그에 'svc:<서비스>/<사용자>'로 남긴다. 관리 기능은 못 쓴다.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from dataclasses import dataclass

import sqlcipher3
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

IDLE_TIMEOUT = 30 * 60
ABSOLUTE_TIMEOUT = 8 * 60 * 60
MAX_FAILURES = 5
FAILURE_WINDOW = 15 * 60
LOCK_SECONDS = 15 * 60
MIN_PASSWORD = 8  # 로그인 실패 제한(15분에 5번 → 15분 잠금)과 함께 (사용자 결정 2026-11-30)
_USERNAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,31}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username   TEXT PRIMARY KEY,
    pw_hash    TEXT NOT NULL,
    is_admin   INTEGER NOT NULL DEFAULT 0,
    disabled   INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    last_seen  REAL NOT NULL,
    ip         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_failures (
    key          TEXT PRIMARY KEY,   -- 'user:<이름>' 또는 'ip:<주소>'
    count        INTEGER NOT NULL,
    first_at     REAL NOT NULL,
    locked_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS service_tokens (
    name       TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    revoked    INTEGER NOT NULL DEFAULT 0,
    last_used  REAL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id       INTEGER PRIMARY KEY,
    ts       REAL NOT NULL,
    username TEXT,
    action   TEXT NOT NULL,          -- login|login_failed|logout|search|view|image|admin
    target   TEXT,
    ip       TEXT
);
"""

_hasher = PasswordHasher()  # argon2id, 라이브러리 권장 기본값
_DUMMY_HASH = _hasher.hash("satsat-dummy-password")


class AuthError(Exception):
    """로그인 실패. 메시지는 화면에 그대로 보여도 되는 문구만."""


class LockedError(AuthError):
    pass


@dataclass(frozen=True)
class Session:
    username: str
    is_admin: bool
    token_hash: str
    is_service: bool = False  # 서비스 토큰으로 들어온 요청 (쿠키 아님)


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    conn.executescript(SCHEMA)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii", "replace")).hexdigest()


# ───────── 계정 ─────────


def check_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
    if len(set(password)) < 6:
        raise ValueError("비밀번호에 서로 다른 글자를 더 섞어 주세요.")


def add_user(
    conn: sqlcipher3.Connection, username: str, password: str, *, admin: bool = False
) -> None:
    ensure_schema(conn)
    if not _USERNAME_RE.fullmatch(username):
        raise ValueError("계정 이름은 영소문자로 시작하는 3~32자(영소문자·숫자·_.-)입니다.")
    check_password_policy(password)
    with conn:
        try:
            conn.execute(
                "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES (?,?,?,?)",
                (username, _hasher.hash(password), int(admin), time.time()),
            )
        except sqlcipher3.IntegrityError as e:
            raise ValueError("이미 있는 계정입니다.") from e


def set_password(conn: sqlcipher3.Connection, username: str, password: str) -> None:
    check_password_policy(password)
    with conn:
        n = conn.execute(
            "UPDATE users SET pw_hash=? WHERE username=?", (_hasher.hash(password), username)
        ).rowcount
        if not n:
            raise ValueError("없는 계정입니다.")
        conn.execute("DELETE FROM sessions WHERE username=?", (username,))  # 기존 세션 끊기


def set_disabled(conn: sqlcipher3.Connection, username: str, disabled: bool) -> None:
    with conn:
        conn.execute("UPDATE users SET disabled=? WHERE username=?", (int(disabled), username))
        if disabled:
            conn.execute("DELETE FROM sessions WHERE username=?", (username,))


# ───────── 로그인 ─────────


def _locked(conn: sqlcipher3.Connection, keys: list[str], now: float) -> bool:
    q = f"SELECT MAX(locked_until) FROM login_failures WHERE key IN ({','.join('?' * len(keys))})"
    until = conn.execute(q, keys).fetchone()[0]
    return bool(until and until > now)


def _record_failure(conn: sqlcipher3.Connection, keys: list[str], now: float) -> None:
    for key in keys:
        row = conn.execute(
            "SELECT count, first_at FROM login_failures WHERE key=?", (key,)
        ).fetchone()
        if row is None or now - row[1] > FAILURE_WINDOW:
            count, first = 1, now
        else:
            count, first = row[0] + 1, row[1]
        locked = now + LOCK_SECONDS if count >= MAX_FAILURES else 0
        conn.execute(
            "INSERT OR REPLACE INTO login_failures VALUES (?,?,?,?)", (key, count, first, locked)
        )


def login(
    conn: sqlcipher3.Connection, username: str, password: str, ip: str, *, now: float | None = None
) -> tuple[str, Session]:
    """성공하면 (쿠키에 넣을 토큰, 세션). 실패 사유는 구분해 알려주지 않는다."""
    ensure_schema(conn)
    now = time.time() if now is None else now
    username = username.strip().lower()
    keys = [f"user:{username}", f"ip:{ip}"]
    # 실패 기록·감사 로그는 커밋한 뒤에 예외를 던진다 (with 안에서 던지면 롤백된다)
    with conn:
        if _locked(conn, keys, now):
            audit(conn, username, "login_locked", None, ip, now=now, commit=False)
            failure: AuthError | None = LockedError(
                "로그인 시도가 너무 많습니다. 15분 뒤에 다시 시도하세요."
            )
        else:
            row = conn.execute(
                "SELECT pw_hash, is_admin, disabled FROM users WHERE username=?", (username,)
            ).fetchone()
            try:
                ok = _hasher.verify(row[0] if row else _DUMMY_HASH, password) and row is not None
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                ok = False
            failure = None
            if not ok or row[2]:
                _record_failure(conn, keys, now)
                audit(conn, username, "login_failed", None, ip, now=now, commit=False)
                failure = AuthError("계정 또는 비밀번호가 올바르지 않습니다.")
    if failure is not None:
        raise failure
    with conn:
        conn.execute("DELETE FROM login_failures WHERE key=?", (keys[0],))
        if _hasher.check_needs_rehash(row[0]):
            conn.execute(
                "UPDATE users SET pw_hash=? WHERE username=?", (_hasher.hash(password), username)
            )
        token = secrets.token_urlsafe(32)
        th = _token_hash(token)
        conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (th, username, now, now, ip))
        conn.execute(
            "DELETE FROM sessions WHERE last_seen < ? OR created_at < ?",
            (now - IDLE_TIMEOUT, now - ABSOLUTE_TIMEOUT),
        )
        audit(conn, username, "login", None, ip, now=now, commit=False)
    return token, Session(username, bool(row[1]), th)


def get_session(
    conn: sqlcipher3.Connection, token: str | None, *, now: float | None = None
) -> Session | None:
    """유효한 세션이면 마지막 사용 시각을 갱신해 돌려준다."""
    if not token or len(token) > 100:
        return None
    now = time.time() if now is None else now
    th = _token_hash(token)
    row = conn.execute(
        "SELECT s.username, s.created_at, s.last_seen, u.is_admin, u.disabled "
        "FROM sessions s JOIN users u ON u.username = s.username WHERE s.token_hash=?",
        (th,),
    ).fetchone()
    if row is None:
        return None
    username, created, last_seen, is_admin, disabled = row
    with conn:
        if disabled or now - last_seen > IDLE_TIMEOUT or now - created > ABSOLUTE_TIMEOUT:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
            return None
        conn.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, th))
    return Session(username, bool(is_admin), th)


def logout(conn: sqlcipher3.Connection, session: Session) -> None:
    with conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (session.token_hash,))


# ───────── 서비스 토큰 (D-45) ─────────

SERVICE_TOKEN_PREFIX = "sst_"
SERVICE_PREFIX = "svc:"
LAST_USED_EVERY = 60  # 마지막 사용 시각은 이 간격으로만 기록 (요청마다 쓰지 않게)


def issue_service_token(conn: sqlcipher3.Connection, name: str) -> str:
    """서비스 토큰 발급(있으면 새로 바꿔 예전 것은 무효). 토큰 원문은 이때 한 번만 돌려준다."""
    if not _USERNAME_RE.match(name):
        raise ValueError("서비스 이름은 영문 소문자로 시작하는 3~32자(소문자·숫자·_.-)입니다.")
    token = SERVICE_TOKEN_PREFIX + secrets.token_urlsafe(32)
    with conn:
        conn.execute(
            "INSERT INTO service_tokens(name, token_hash, created_at, revoked) VALUES (?,?,?,0) "
            "ON CONFLICT(name) DO UPDATE SET token_hash=excluded.token_hash, "
            "created_at=excluded.created_at, revoked=0, last_used=NULL",
            (name, _token_hash(token), time.time()),
        )
    return token


def revoke_service_token(conn: sqlcipher3.Connection, name: str) -> None:
    with conn:
        cur = conn.execute("UPDATE service_tokens SET revoked=1 WHERE name=?", (name,))
    if cur.rowcount == 0:
        raise ValueError("그런 서비스 토큰이 없습니다.")


def list_service_tokens(conn: sqlcipher3.Connection) -> list[tuple[str, float, bool, float | None]]:
    """(이름, 발급 시각, 폐기 여부, 마지막 사용 시각)."""
    return [
        (n, c, bool(r), u)
        for n, c, r, u in conn.execute(
            "SELECT name, created_at, revoked, last_used FROM service_tokens ORDER BY name"
        )
    ]


def get_service_session(
    conn: sqlcipher3.Connection,
    token: str | None,
    on_behalf: str | None,
    *,
    now: float | None = None,
) -> Session | None:
    """유효한 서비스 토큰이면 서비스 세션. 요청자(on_behalf)는 계정 이름 규칙을 따라야 한다."""
    if not token or len(token) > 100 or not token.startswith(SERVICE_TOKEN_PREFIX):
        return None
    if on_behalf is not None and not _USERNAME_RE.match(on_behalf):
        return None
    now = time.time() if now is None else now
    th = _token_hash(token)
    row = conn.execute(
        "SELECT name, last_used FROM service_tokens WHERE token_hash=? AND revoked=0", (th,)
    ).fetchone()
    if row is None:
        return None
    name, last_used = row
    if last_used is None or now - last_used > LAST_USED_EVERY:
        with conn:
            conn.execute("UPDATE service_tokens SET last_used=? WHERE name=?", (now, name))
    who = f"{SERVICE_PREFIX}{name}" + (f"/{on_behalf}" if on_behalf else "")
    return Session(who, False, th, is_service=True)


# ───────── 감사 로그 ─────────


def audit(
    conn: sqlcipher3.Connection,
    username: str | None,
    action: str,
    target: str | None,
    ip: str | None,
    *,
    now: float | None = None,
    commit: bool = True,
) -> None:
    conn.execute(
        "INSERT INTO audit_log(ts, username, action, target, ip) VALUES (?,?,?,?,?)",
        (time.time() if now is None else now, username, action, (target or "")[:500] or None, ip),
    )
    if commit:
        conn.commit()


# ───────── 요청 속도 제한 (메모리) ─────────


class RateLimiter:
    """사용자·종류별 최근 60초 요청 수 제한 (대량 수집 방지)."""

    def __init__(self, limits: dict[str, int]) -> None:
        self.limits = limits
        self._hits: dict[tuple[str, str], list[float]] = {}

    def allow(self, who: str, kind: str, *, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        hits = [t for t in self._hits.get((who, kind), []) if now - t < 60]
        if len(hits) >= self.limits.get(kind, 10**9):
            self._hits[(who, kind)] = hits
            return False
        hits.append(now)
        self._hits[(who, kind)] = hits
        return True
