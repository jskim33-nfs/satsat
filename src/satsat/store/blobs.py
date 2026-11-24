"""암호화 파일 저장소 (페이지 이미지·변환 PDF·캐시·벡터 등).

- AES-256-GCM, 파일마다 무작위 nonce. 연관 데이터(AAD)에 blob ID를 묶어 파일 바꿔치기를 감지한다.
- blob ID는 32자리 16진수. 무작위(put) 또는 이름 기반 HMAC(put_named).
  원본 파일명·해시가 드러나지 않는다.
- 쓰기는 임시 파일 → 교체로 원자적. 복호화는 메모리에서만.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from satsat.security.keys import derive_key

MAGIC = b"SSB1"
NONCE_BYTES = 12
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class BlobError(RuntimeError):
    """blob을 찾을 수 없거나 복호화·무결성 검증에 실패했을 때."""


def is_valid_blob_id(blob_id: str) -> bool:
    return bool(_ID_RE.fullmatch(blob_id))


class BlobStore:
    def __init__(self, root: Path, key: bytes) -> None:
        self.root = root
        self._aead = AESGCM(derive_key(key, "blob-encryption"))
        self._name_key = derive_key(key, "blob-naming")
        self._tmp = root / "_tmp"
        self._tmp.mkdir(parents=True, exist_ok=True)

    # ── ID ──
    def named_id(self, namespace: str, name: str) -> str:
        """이름에서 결정적 ID를 만든다 (예: 파일 해시 → 변환 PDF 캐시). 키 없이는 역추적 불가."""
        msg = namespace.encode("utf-8") + b"\x00" + name.encode("utf-8")
        return hmac.new(self._name_key, msg, hashlib.sha256).hexdigest()[:32]

    def _path(self, blob_id: str) -> Path:
        if not is_valid_blob_id(blob_id):
            raise BlobError("잘못된 blob ID입니다.")
        return self.root / blob_id[:2] / f"{blob_id}.bin"

    # ── 쓰기 ──
    def put(self, data: bytes) -> str:
        blob_id = secrets.token_hex(16)
        self._write(blob_id, data)
        return blob_id

    def put_named(self, namespace: str, name: str, data: bytes) -> str:
        blob_id = self.named_id(namespace, name)
        self._write(blob_id, data)
        return blob_id

    def _write(self, blob_id: str, data: bytes) -> None:
        path = self._path(blob_id)
        nonce = secrets.token_bytes(NONCE_BYTES)
        sealed = MAGIC + nonce + self._aead.encrypt(nonce, data, MAGIC + blob_id.encode("ascii"))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._tmp / f"{secrets.token_hex(8)}.part"
        try:
            with open(tmp, "wb") as f:
                f.write(sealed)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    # ── 읽기·삭제 ──
    def get(self, blob_id: str) -> bytes:
        path = self._path(blob_id)
        try:
            sealed = path.read_bytes()
        except FileNotFoundError as e:
            raise BlobError("blob이 없습니다.") from e
        if len(sealed) < len(MAGIC) + NONCE_BYTES + 16 or not sealed.startswith(MAGIC):
            raise BlobError("blob 형식이 올바르지 않습니다.")
        nonce = sealed[len(MAGIC) : len(MAGIC) + NONCE_BYTES]
        try:
            return self._aead.decrypt(
                nonce, sealed[len(MAGIC) + NONCE_BYTES :], MAGIC + blob_id.encode("ascii")
            )
        except InvalidTag as e:
            raise BlobError("blob 무결성 검증 실패 (키 불일치 또는 변조).") from e

    def exists(self, blob_id: str) -> bool:
        return self._path(blob_id).exists()

    def delete(self, blob_id: str) -> None:
        self._path(blob_id).unlink(missing_ok=True)
