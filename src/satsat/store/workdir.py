"""평문 작업 폴더 (SECURITY.md 2절의 예외).

한글·PowerPoint·LibreOffice처럼 외부 프로세스가 평문 파일을 써야 하는 단계에서만 쓴다.
- 기본 폴더는 디스크 암호화(EFS 등)가 적용된 곳이어야 한다.
- 작업이 끝나면(예외가 나도) 즉시 삭제한다. 비정상 종료로 남은 폴더는 cleanup_stale로 지운다.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_FILE_ATTRIBUTE_ENCRYPTED = 0x4000
_PREFIX = "job-"


class WorkdirError(RuntimeError):
    """작업 폴더 보안 조건을 만족하지 못할 때."""


def is_os_encrypted(path: Path) -> bool:
    """Windows EFS 암호화 표시 여부. 다른 OS에서는 False."""
    if sys.platform != "win32":
        return False
    return bool(os.stat(path).st_file_attributes & _FILE_ATTRIBUTE_ENCRYPTED)


def _force_remove(func, path, _exc) -> None:  # noqa: ANN001 - shutil onerror 시그니처
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _remove_tree(path: Path) -> None:
    for attempt in range(5):
        try:
            shutil.rmtree(path, onerror=_force_remove)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            # 외부 프로세스가 파일을 막 놓는 중일 수 있음
            time.sleep(0.2 * (attempt + 1))
    shutil.rmtree(path, onerror=_force_remove)


@contextmanager
def plaintext_workdir(
    base: Path, purpose: str, *, require_encrypted: bool = True
) -> Iterator[Path]:
    """작업용 임시 폴더를 만들고, 블록이 끝나면 지운다."""
    if not re.fullmatch(r"[a-z0-9-]{1,32}", purpose):
        raise ValueError("purpose는 영소문자·숫자·하이픈만 허용합니다.")
    base.mkdir(parents=True, exist_ok=True)
    if require_encrypted and not is_os_encrypted(base):
        raise WorkdirError(
            "평문 작업 폴더가 디스크 암호화(EFS/BitLocker) 영역이 아닙니다. "
            "`cipher /e <폴더>`로 암호화하거나 설정을 확인하세요."
        )
    path = base / f"{_PREFIX}{purpose}-{secrets.token_hex(8)}"
    path.mkdir()
    try:
        yield path
    finally:
        _remove_tree(path)


def cleanup_stale(base: Path) -> int:
    """비정상 종료로 남은 작업 폴더를 지운다. 지운 개수를 돌려준다."""
    if not base.exists():
        return 0
    removed = 0
    for child in base.iterdir():
        if child.is_dir() and child.name.startswith(_PREFIX):
            _remove_tree(child)
            removed += 1
    return removed
