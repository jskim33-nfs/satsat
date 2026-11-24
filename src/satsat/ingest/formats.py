"""지원 형식과 실제 형식 판별.

확장자를 믿지 않고 파일 시그니처·ZIP 구조로 판별한다.
(예: 이름이 .hwpx인 바이너리 HWP, 암호가 걸려 OLE로 감싸진 .pptx)
원본은 읽기 전용으로 앞부분만 읽는다.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# P0 지원 형식 (PRD 4.1)
SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".hwp": "hwp",
    ".hwpx": "hwpx",
    ".ppt": "ppt",
    ".pptx": "pptx",
    ".pdf": "pdf",
    ".xls": "xls",
    ".xlsx": "xlsx",
    ".jpg": "jpg",
    ".jpeg": "jpg",
    ".png": "png",
}

_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP = b"PK\x03\x04"
_OLE_FAMILY = {"hwp", "ppt", "xls"}
_OOXML_TO_OLE = {"hwpx": "hwp", "pptx": "ppt", "xlsx": "xls"}


@dataclass(frozen=True)
class Detected:
    format: str | None  # None이면 판별 실패
    flags: tuple[str, ...] = field(default=())
    reason: str = ""


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_EXTENSIONS


def _zip_kind(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "mimetype" in names:
                mime = z.read("mimetype")[:64]
                if b"hwp" in mime:
                    return "hwpx"
            if any(n.startswith("Contents/section") for n in names):
                return "hwpx"
            if "ppt/presentation.xml" in names:
                return "pptx"
            if "xl/workbook.xml" in names:
                return "xlsx"
    except (zipfile.BadZipFile, OSError):
        return None
    return None


def detect_format(path: Path) -> Detected:
    ext_format = SUPPORTED_EXTENSIONS.get(path.suffix.lower())
    with open(path, "rb") as f:
        head = f.read(1024)

    if b"%PDF-" in head:
        return _result("pdf", ext_format)
    if head.startswith(b"\xff\xd8\xff"):
        return _result("jpg", ext_format)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return _result("png", ext_format)
    if head.startswith(_ZIP):
        kind = _zip_kind(path)
        if kind is None:
            return Detected(None, reason="ZIP이지만 HWPX·PPTX·XLSX 구조가 아님")
        return _result(kind, ext_format)
    if head.startswith(_OLE):
        if ext_format in _OLE_FAMILY:
            return Detected(ext_format)
        if ext_format in _OOXML_TO_OLE:
            if ext_format == "hwpx":
                # 실제 자료에 존재: 바이너리 HWP를 .hwpx로 저장한 파일
                return Detected("hwp", ("extension_mismatch",))
            # 암호가 걸린 OOXML은 OLE 컨테이너로 감싸진다
            return Detected(_OOXML_TO_OLE[ext_format], ("extension_mismatch", "encrypted_suspect"))
        return Detected(None, reason="OLE 문서지만 확장자로 종류를 알 수 없음")
    if not head:
        return Detected(None, reason="빈 파일")
    return Detected(None, reason="알 수 없는 파일 시그니처")


def _result(actual: str, ext_format: str | None) -> Detected:
    if ext_format is not None and ext_format != actual:
        return Detected(actual, ("extension_mismatch",))
    return Detected(actual)
