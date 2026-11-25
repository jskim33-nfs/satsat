"""암호화 저장 계층 테스트 (PRD 완료 기준 12, SECURITY.md 2·7절)."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from pathlib import Path

import pytest

from satsat.security.keys import (
    InMemoryKeyProvider,
    KeyStoreError,
    derive_key,
    export_key_backup,
    import_key_backup,
)
from satsat.store.blobs import BlobError, BlobStore
from satsat.store.db import DatabaseKeyError, connect
from satsat.store.storage import KeyMismatchError, Storage
from satsat.store.workdir import WorkdirError, cleanup_stale, plaintext_workdir

# 합성 표식 문장 — 저장 후 디스크 어디에도 평문으로 나오면 안 된다
MARKER = "합성표식-전기적용융흔-단면관찰-7f3a"


def _all_bytes(root: Path) -> list[tuple[Path, bytes]]:
    return [(p, p.read_bytes()) for p in root.rglob("*") if p.is_file()]


def _contains_plaintext(data: bytes, text: str) -> bool:
    return any(text.encode(enc) in data for enc in ("utf-8", "utf-16-le", "cp949"))


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)


# ───────── 키 ─────────


def test_derive_key_is_deterministic_and_purpose_bound() -> None:
    master = os.urandom(32)
    assert derive_key(master, "a") == derive_key(master, "a")
    assert derive_key(master, "a") != derive_key(master, "b")
    assert len(derive_key(master, "a")) == 32


def test_key_backup_roundtrip(tmp_path: Path) -> None:
    key = os.urandom(32)
    path = tmp_path / "backup.json"
    export_key_backup(key, "충분히-긴-비밀번호", path)
    assert key.hex() not in path.read_text(encoding="utf-8")
    assert import_key_backup(path, "충분히-긴-비밀번호") == key
    with pytest.raises(KeyStoreError):
        import_key_backup(path, "틀린-비밀번호입니다")
    with pytest.raises(FileExistsError):
        export_key_backup(key, "충분히-긴-비밀번호", path)
    with pytest.raises(ValueError):
        export_key_backup(key, "짧음", tmp_path / "other.json")


# ───────── blob ─────────


def test_blob_roundtrip_and_no_plaintext_on_disk(storage: Storage) -> None:
    data = (MARKER * 50).encode("utf-8")
    blob_id = storage.blobs.put(data)
    assert storage.blobs.get(blob_id) == data
    for path, raw in _all_bytes(storage.data_dir):
        assert not _contains_plaintext(raw, MARKER), path


def test_blob_ids_are_random_and_named_ids_hide_name(storage: Storage) -> None:
    ids = {storage.blobs.put(b"x") for _ in range(50)}
    assert len(ids) == 50
    named = storage.blobs.put_named("pdf-cache", "secret-report.hwp", b"pdf")
    assert named == storage.blobs.named_id("pdf-cache", "secret-report.hwp")
    assert named != storage.blobs.named_id("thumb", "secret-report.hwp")
    assert "secret" not in named  # 16진수 ID에는 s·r·t가 나올 수 없으므로 우연 일치 없음
    assert storage.blobs.get(named) == b"pdf"


def test_blob_tamper_detected(storage: Storage) -> None:
    blob_id = storage.blobs.put(b"original content")
    path = storage.blobs._path(blob_id)
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 0x01
    path.write_bytes(bytes(raw))
    with pytest.raises(BlobError):
        storage.blobs.get(blob_id)


def test_blob_swap_detected(storage: Storage) -> None:
    a = storage.blobs.put(b"document A")
    b = storage.blobs.put(b"document B")
    storage.blobs._path(b).write_bytes(storage.blobs._path(a).read_bytes())
    with pytest.raises(BlobError):
        storage.blobs.get(b)


def test_blob_wrong_key_fails(tmp_path: Path) -> None:
    root = tmp_path / "blobs"
    blob_id = BlobStore(root, os.urandom(32)).put(b"secret")
    with pytest.raises(BlobError):
        BlobStore(root, os.urandom(32)).get(blob_id)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "ABCDEF", "0" * 31, "g" * 32, "..\\x" * 8])
def test_blob_rejects_invalid_ids(storage: Storage, bad: str) -> None:
    with pytest.raises(BlobError):
        storage.blobs.get(bad)


def test_blob_delete(storage: Storage) -> None:
    blob_id = storage.blobs.put(b"x")
    storage.blobs.delete(blob_id)
    assert not storage.blobs.exists(blob_id)
    with pytest.raises(BlobError):
        storage.blobs.get(blob_id)


# ───────── DB ─────────


def test_db_encrypted_on_disk(storage: Storage) -> None:
    conn = storage.connect()
    conn.execute("CREATE TABLE chunk (id INTEGER PRIMARY KEY, text TEXT)")
    for _ in range(200):
        conn.execute("INSERT INTO chunk(text) VALUES (?)", (MARKER,))
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()

    db_files = list(storage.data_dir.glob("meta.db*"))
    assert db_files
    for path in db_files:
        raw = path.read_bytes()
        assert not raw.startswith(b"SQLite format 3\x00")
        assert not _contains_plaintext(raw, MARKER)

    # 일반 sqlite3로는 열 수 없다
    plain = sqlite3.connect(storage.data_dir / "meta.db")
    with pytest.raises(sqlite3.DatabaseError):
        plain.execute("SELECT * FROM chunk").fetchall()
    plain.close()

    # 올바른 키로는 읽힌다
    conn = storage.connect()
    assert conn.execute("SELECT count(*) FROM chunk").fetchone()[0] == 200
    conn.close()


def test_db_wrong_key_fails(tmp_path: Path) -> None:
    path = tmp_path / "meta.db"
    conn = connect(path, os.urandom(32))
    conn.execute("CREATE TABLE t (x)")
    conn.commit()
    conn.close()
    with pytest.raises(DatabaseKeyError):
        connect(path, os.urandom(32))


# ───────── 키 표식 ─────────


def test_storage_rejects_other_key(tmp_path: Path) -> None:
    data = tmp_path / "data"
    Storage(data, InMemoryKeyProvider(), require_encrypted_workdir=False)
    with pytest.raises(KeyMismatchError):
        Storage(data, InMemoryKeyProvider(), require_encrypted_workdir=False)


def test_storage_reopens_with_same_key(tmp_path: Path) -> None:
    keys = InMemoryKeyProvider()
    s1 = Storage(tmp_path / "data", keys, require_encrypted_workdir=False)
    blob_id = s1.blobs.put(b"persist")
    s2 = Storage(tmp_path / "data", keys, require_encrypted_workdir=False)
    assert s2.blobs.get(blob_id) == b"persist"


# ───────── 작업 폴더 ─────────


def test_workdir_removed_after_use_and_on_error(storage: Storage) -> None:
    with storage.workdir("convert") as wd:
        (wd / "plain.txt").write_text(MARKER, encoding="utf-8")
        inside = wd
    assert not inside.exists()

    with pytest.raises(RuntimeError), storage.workdir("convert") as wd:
        (wd / "plain.txt").write_text(MARKER, encoding="utf-8")
        inside = wd
        raise RuntimeError("변환 실패 모의")
    assert not inside.exists()
    for _, raw in _all_bytes(storage.data_dir):
        assert not _contains_plaintext(raw, MARKER)


def test_workdir_requires_os_encryption_by_default(tmp_path: Path) -> None:
    from satsat.store.workdir import is_os_encrypted

    if is_os_encrypted(tmp_path):
        pytest.skip("임시 폴더가 이미 암호화 영역")
    with pytest.raises(WorkdirError), plaintext_workdir(tmp_path / "work", "convert"):
        pass


def test_workdir_rejects_bad_purpose(tmp_path: Path) -> None:
    with (
        pytest.raises(ValueError),
        plaintext_workdir(tmp_path, "../escape", require_encrypted=False),
    ):
        pass


def test_cleanup_stale_removes_leftovers(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    base = tmp_path / "work"
    # 끝난 프로세스의 폴더 → 지움
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True, check=True)  # fmt: skip
    dead = base / f"job-convert-p{done.stdout.strip()}-{'0' * 16}"
    dead.mkdir(parents=True)
    (dead / "left.pdf").write_bytes(b"%PDF")
    # 살아 있는 프로세스(나)의 폴더 → 남김 (다른 프로세스가 쓰는 중인 작업 폴더 보호)
    live = base / f"job-convert-p{os.getpid()}-{'1' * 16}"
    live.mkdir()
    # 프로세스 ID 없는 옛 형식: 오래된 것만 지움
    old, recent = base / "job-convert-deadbeef", base / "job-convert-cafebabe"
    old.mkdir()
    recent.mkdir()
    os.utime(old, (0, 0))
    (base / "keep-me").mkdir()
    assert cleanup_stale(base) == 2
    assert not dead.exists() and not old.exists()
    assert live.exists() and recent.exists() and (base / "keep-me").exists()


def test_workdir_name_has_owner_pid(tmp_path: Path) -> None:
    import os

    with plaintext_workdir(tmp_path, "ocr", require_encrypted=False) as wd:
        assert f"-p{os.getpid()}-" in wd.name
        assert cleanup_stale(tmp_path) == 0 and wd.exists()


# ───────── 실제 자격 증명 관리자 (선택 실행) ─────────


@pytest.mark.skipif(
    os.environ.get("SATSAT_TEST_CREDMAN") != "1", reason="SATSAT_TEST_CREDMAN=1일 때만 실행"
)
def test_windows_credential_provider_roundtrip() -> None:
    import secrets

    import win32cred

    from satsat.security.keys import WindowsCredentialKeyProvider

    target = f"satsat-test/{secrets.token_hex(4)}"
    try:
        with pytest.raises(KeyStoreError):
            WindowsCredentialKeyProvider(target).master_key()
        key = WindowsCredentialKeyProvider(target, create=True).master_key()
        assert WindowsCredentialKeyProvider(target).master_key() == key
    finally:
        with contextlib.suppress(Exception):
            win32cred.CredDelete(target, win32cred.CRED_TYPE_GENERIC)
