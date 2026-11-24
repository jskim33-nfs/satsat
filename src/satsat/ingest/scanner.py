"""원본 폴더 탐색 (읽기 전용)."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from satsat.ingest.formats import is_supported

_SKIP_PREFIXES = ("~$", ".~lock", "._")
_SKIP_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
_HASH_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class FileEntry:
    root: Path
    rel_path: str  # POSIX 형식 상대 경로
    size: int
    mtime_ns: int

    @property
    def path(self) -> Path:
        return self.root / self.rel_path


@dataclass
class ScanStats:
    supported: int = 0
    unsupported: int = 0
    skipped_system: int = 0
    unreadable: int = 0


def _is_system_file(name: str) -> bool:
    lower = name.lower()
    return lower in _SKIP_NAMES or lower.startswith(_SKIP_PREFIXES)


def scan(roots: tuple[Path, ...], stats: ScanStats | None = None) -> Iterator[FileEntry]:
    """지원 형식 파일을 하위 폴더까지 찾는다. 심볼릭 링크는 따라가지 않는다."""
    stats = stats if stats is not None else ScanStats()
    for root in roots:
        root = root.resolve()
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            for name in sorted(filenames):
                if _is_system_file(name):
                    stats.skipped_system += 1
                    continue
                path = Path(dirpath) / name
                if not is_supported(path):
                    stats.unsupported += 1
                    continue
                try:
                    st = path.stat()
                except OSError:
                    stats.unreadable += 1
                    continue
                stats.supported += 1
                yield FileEntry(root, path.relative_to(root).as_posix(), st.st_size, st.st_mtime_ns)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(_HASH_CHUNK):
            h.update(chunk)
    return h.hexdigest()
