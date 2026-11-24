"""저장 계층 진입점. 모든 디스크 쓰기는 이 객체를 통한다 (CLAUDE.md 기술 규칙).

데이터 폴더 구조:
  <data_dir>/blobs/      암호화 파일 저장소
  <data_dir>/meta.db     SQLCipher 메타 DB
  <data_dir>/keycheck    현재 키가 이 데이터 폴더의 키인지 확인하는 표식 (암호문)
  <data_dir>/work/       평문 작업 폴더 (EFS)
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import sqlcipher3
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from satsat.security.keys import KeyProvider, derive_key
from satsat.store import db as _db
from satsat.store.blobs import BlobStore
from satsat.store.workdir import cleanup_stale, plaintext_workdir

_KEYCHECK_AAD = b"satsat-keycheck-1"


class KeyMismatchError(RuntimeError):
    """데이터 폴더가 다른 키로 만들어졌을 때."""


class Storage:
    def __init__(
        self, data_dir: Path, keys: KeyProvider, *, require_encrypted_workdir: bool = True
    ) -> None:
        self.data_dir = data_dir
        self._master = keys.master_key()
        self.require_encrypted_workdir = require_encrypted_workdir
        data_dir.mkdir(parents=True, exist_ok=True)
        self._verify_or_init_keycheck()
        self.blobs = BlobStore(data_dir / "blobs", self._master)
        self.work_base = data_dir / "work"
        cleanup_stale(self.work_base)

    def _verify_or_init_keycheck(self) -> None:
        path = self.data_dir / "keycheck"
        aead = AESGCM(derive_key(self._master, "keycheck"))
        if path.exists():
            raw = path.read_bytes()
            try:
                aead.decrypt(raw[:12], raw[12:], _KEYCHECK_AAD)
            except InvalidTag as e:
                raise KeyMismatchError(
                    "이 데이터 폴더는 다른 키로 만들어졌습니다. "
                    "키 백업을 복원하거나 다른 폴더를 쓰세요."
                ) from e
            return
        if any(self.data_dir.glob("blobs/*/*.bin")) or (self.data_dir / "meta.db").exists():
            raise KeyMismatchError("키 표식 없이 기존 데이터가 있습니다. 데이터 폴더를 확인하세요.")
        nonce = secrets.token_bytes(12)
        path.write_bytes(nonce + aead.encrypt(nonce, b"ok", _KEYCHECK_AAD))

    def connect(self) -> sqlcipher3.Connection:
        return _db.connect(self.data_dir / "meta.db", self._master)

    @contextmanager
    def workdir(self, purpose: str) -> Iterator[Path]:
        with plaintext_workdir(
            self.work_base, purpose, require_encrypted=self.require_encrypted_workdir
        ) as path:
            yield path
