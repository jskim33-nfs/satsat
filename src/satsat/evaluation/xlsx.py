"""최소 xlsx 읽기 (표준 라이브러리만). 평가셋 작성 양식처럼 값만 있는 단순한 시트용.

xlsx = zip 안의 XML. 공유 문자열·인라인 문자열·숫자 셀을 읽는다. 수식은 저장된 결과값을 쓴다.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")


class XlsxError(ValueError):
    pass


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _text(el: ET.Element) -> str:
    return "".join(t.text or "" for t in el.iter(f"{{{_NS['m']}}}t"))


def read_sheet(path: Path, sheet_name: str | None = None) -> list[list[str]]:
    """시트를 행 목록(셀 문자열)으로. sheet_name이 없으면 첫 시트."""
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise XlsxError("xlsx 파일이 아닙니다 (암호가 걸렸거나 손상).") from e
    with zf:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        sheets = wb.findall("m:sheets/m:sheet", _NS)
        if not sheets:
            raise XlsxError("시트가 없습니다.")
        chosen = sheets[0]
        if sheet_name is not None:
            named = [s for s in sheets if s.get("name") == sheet_name]
            if not named:
                raise XlsxError(f"'{sheet_name}' 시트가 없습니다.")
            chosen = named[0]
        rid = chosen.get(f"{{{_NS['r']}}}id")
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        target = next(
            (r.get("Target") for r in rels.findall("rel:Relationship", _NS) if r.get("Id") == rid),
            None,
        )
        if target is None:
            raise XlsxError("시트 위치를 찾을 수 없습니다.")
        sheet_path = (
            target.lstrip("/") if target.startswith("/") else str(PurePosixPath("xl") / target)
        )
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared = [_text(si) for si in sst.findall("m:si", _NS)]
        root = ET.fromstring(zf.read(sheet_path))

    rows: list[list[str]] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        r_no = int(row.get("r", len(rows) + 1))
        while len(rows) < r_no - 1:
            rows.append([])
        cells: list[str] = []
        for c in row.findall("m:c", _NS):
            m = _REF_RE.match(c.get("r", ""))
            col = _col_index(m.group(1)) if m else len(cells)
            kind = c.get("t")
            if kind == "s":
                v = c.find("m:v", _NS)
                value = shared[int(v.text)] if v is not None and v.text else ""
            elif kind == "inlineStr":
                is_ = c.find("m:is", _NS)
                value = _text(is_) if is_ is not None else ""
            else:
                v = c.find("m:v", _NS)
                value = v.text or "" if v is not None else ""
                if kind is None and value.endswith(".0"):
                    value = value[:-2]  # 12.0 → 12
            while len(cells) < col:
                cells.append("")
            cells.append(value)
        rows.append(cells)
    return rows
