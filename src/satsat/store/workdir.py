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
    # 이름에 소유 프로세스 ID — 다른 프로세스의 cleanup_stale이 쓰는 중인 폴더를 지우지 않게
    path = base / f"{_PREFIX}{purpose}-p{os.getpid()}-{secrets.token_hex(8)}"
    path.mkdir()
    try:
        yield path
    finally:
        _remove_tree(path)


_PID_RE = re.compile(r"-p(\d+)-[0-9a-f]{16}$")
LEGACY_STALE_SECONDS = 6 * 3600  # 프로세스 ID가 없는 옛 형식 폴더는 이만큼 지난 것만


def pid_alive(pid: int) -> bool:
    """프로세스가 살아 있는지 (Windows: OpenProcess + 종료 코드)."""
    if pid == os.getpid():
        return True
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.GetLastError() == 5  # 접근 거부 = 살아 있는 다른 계정 프로세스
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def cleanup_stale(base: Path) -> int:
    """비정상 종료로 남은 작업 폴더를 지운다. 살아 있는 프로세스의 폴더는 건드리지 않는다."""
    if not base.exists():
        return 0
    removed = 0
    now = time.time()
    for child in base.iterdir():
        if not (child.is_dir() and child.name.startswith(_PREFIX)):
            continue
        m = _PID_RE.search(child.name)
        if m:
            if pid_alive(int(m.group(1))):
                continue
        elif now - child.stat().st_mtime < LEGACY_STALE_SECONDS:
            continue
        try:
            _remove_tree(child)
        except OSError:
            continue  # 아직 누가 쥐고 있으면 다음 기회에
        removed += 1
    return removed
