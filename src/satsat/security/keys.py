"""암호화 키 관리.

마스터 키(256비트)는 데이터 폴더가 아닌 곳에 둔다 (SECURITY.md 2절).
- 운영: Windows 자격 증명 관리자 (사용자 계정의 DPAPI로 보호)
- 테스트: 메모리 키

용도별 키(DB, 파일 저장소 등)는 마스터 키에서 HKDF로 파생한다.
"""

from __future__ import annotations

import base64
import json
import secrets
from pathlib import Path
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

KEY_BYTES = 32
DEFAULT_CREDENTIAL_TARGET = "satsat/master-key"


class KeyStoreError(RuntimeError):
    """키를 읽거나 만들 수 없을 때."""


class KeyProvider(Protocol):
    def master_key(self) -> bytes: ...


def derive_key(master: bytes, purpose: str) -> bytes:
    """마스터 키에서 용도별 256비트 키를 파생한다 (HKDF-SHA256)."""
    if len(master) != KEY_BYTES:
        raise ValueError("마스터 키 길이가 올바르지 않습니다.")
    return HKDF(
        algorithm=hashes.SHA256(),
        length=KEY_BYTES,
        salt=None,
        info=b"satsat:" + purpose.encode("utf-8"),
    ).derive(master)


class InMemoryKeyProvider:
    """테스트·일회성 실행용. 프로세스가 끝나면 키가 사라진다."""

    def __init__(self, key: bytes | None = None) -> None:
        self._key = key if key is not None else secrets.token_bytes(KEY_BYTES)
        if len(self._key) != KEY_BYTES:
            raise ValueError("마스터 키 길이가 올바르지 않습니다.")

    def master_key(self) -> bytes:
        return self._key


class WindowsCredentialKeyProvider:
    """Windows 자격 증명 관리자에 마스터 키를 보관한다.

    키가 없으면 create=True일 때만 새로 만든다 (기존 데이터를 실수로 못 열게 되는 일 방지).
    """

    def __init__(
        self,
        target: str = DEFAULT_CREDENTIAL_TARGET,
        *,
        create: bool = False,
        user: str = "satsat",
        comment: str = "샅샅 색인 데이터 마스터 키 - 삭제하면 색인을 열 수 없음",
    ) -> None:
        self.target = target
        self.create = create
        self.user = user  # 자격 증명 관리자에 보이는 이름 (이 키를 쓰는 다른 프로그램 PREP 등)
        self.comment = comment
        self._cached: bytes | None = None

    def master_key(self) -> bytes:
        if self._cached is None:
            key = self._read()
            if key is None:
                if not self.create:
                    raise KeyStoreError(
                        "자격 증명 관리자에 마스터 키가 없습니다. 최초 설정이면 키를 생성하고, "
                        "기존 데이터라면 키 백업에서 복원하세요."
                    )
                key = secrets.token_bytes(KEY_BYTES)
                self._write(key)
            self._cached = key
        return self._cached

    def _read(self) -> bytes | None:
        import pywintypes
        import win32cred

        try:
            cred = win32cred.CredRead(self.target, win32cred.CRED_TYPE_GENERIC)
        except pywintypes.error as e:
            if e.winerror == 1168:  # ERROR_NOT_FOUND
                return None
            raise KeyStoreError("자격 증명 관리자를 읽을 수 없습니다.") from e
        blob = cred["CredentialBlob"]
        text = blob.decode("utf-16-le") if isinstance(blob, bytes) else blob
        key = base64.b64decode(text)
        if len(key) != KEY_BYTES:
            raise KeyStoreError("자격 증명 관리자의 키 형식이 올바르지 않습니다.")
        return key

    def _write(self, key: bytes) -> None:
        import win32cred

        win32cred.CredWrite(
            {
                "Type": win32cred.CRED_TYPE_GENERIC,
                "TargetName": self.target,
                "UserName": self.user,
                "CredentialBlob": base64.b64encode(key).decode("ascii"),
                "Comment": self.comment,
                "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
            },
            0,
        )

    def store(self, key: bytes) -> None:
        """백업에서 복원한 키를 저장한다."""
        if len(key) != KEY_BYTES:
            raise ValueError("마스터 키 길이가 올바르지 않습니다.")
        self._write(key)
        self._cached = key


# ───────── 키 백업 (비밀번호로 암호화한 파일) ─────────

_BACKUP_FORMAT = "satsat-key-backup-1"


def _backup_kek(passphrase: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=KEY_BYTES, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))


def export_key_backup(key: bytes, passphrase: str, path: Path) -> None:
    """마스터 키를 비밀번호로 암호화해 파일로 내보낸다. 파일은 PC 밖에 보관한다."""
    if len(passphrase) < 10:
        raise ValueError("백업 비밀번호는 10자 이상이어야 합니다.")
    if path.exists():
        raise FileExistsError("백업 파일이 이미 있습니다. 덮어쓰지 않습니다.")
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    ct = AESGCM(_backup_kek(passphrase, salt)).encrypt(nonce, key, _BACKUP_FORMAT.encode())
    payload = {
        "format": _BACKUP_FORMAT,
        "salt": base64.b64encode(salt).decode(),
        "nonce": base64.b64encode(nonce).decode(),
        "ciphertext": base64.b64encode(ct).decode(),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def import_key_backup(path: Path, passphrase: str) -> bytes:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("format") != _BACKUP_FORMAT:
        raise KeyStoreError("키 백업 파일 형식이 아닙니다.")
    salt = base64.b64decode(payload["salt"])
    nonce = base64.b64decode(payload["nonce"])
    ct = base64.b64decode(payload["ciphertext"])
    try:
        return AESGCM(_backup_kek(passphrase, salt)).decrypt(nonce, ct, _BACKUP_FORMAT.encode())
    except InvalidTag as e:
        raise KeyStoreError("비밀번호가 틀렸거나 백업 파일이 손상되었습니다.") from e
