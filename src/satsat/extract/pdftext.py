"""PDF 텍스트 레이어 읽기: 페이지별 줄과 글자 크기, 책갈피(목차).

변환 PDF의 텍스트 레이어를 본문의 기준으로 쓴다 (D-15). 쪽 번호가 원본과 정확히 맞는다.
"""

from __future__ import annotations

import statistics
import unicodedata
from dataclasses import dataclass

import pypdfium2 as pdfium


@dataclass(frozen=True)
class Line:
    text: str
    size: float  # 대표 글자 크기(pt). 알 수 없으면 0


@dataclass(frozen=True)
class PageLines:
    page_no: int  # 1부터
    lines: tuple[Line, ...]
    chars: int  # 공백 제외 글자 수
    garbled: int  # 사용자 정의 영역·대체 문자·제어 문자 수 (글꼴 인코딩 깨짐 신호)


@dataclass(frozen=True)
class TocEntry:
    level: int  # 0부터
    title: str
    page_no: int  # 1부터


# U+FFFE·U+FFFF: 일부 PDF(한글 프로그램 PDF 출력 등)에서 get_text_range가 공백 앞에 끼워 넣는다
# ('작성￾ 배경'). 글자가 아니므로 버린다 (2026-12-02, 행안부 「재난·사고 피해조사」)
NONCHARS = "￾￿"


def _is_garbled(c: str) -> bool:
    o = ord(c)
    if 0xE000 <= o <= 0xF8FF or o == 0xFFFD:
        return True
    return unicodedata.category(c) == "Cc" and c not in "\r\n\t"


def _page_lines(textpage: pdfium.PdfTextPage) -> tuple[list[Line], int, int]:
    text = textpage.get_text_range()
    n = textpage.count_chars()
    # get_text_range 글자 위치와 글자 색인이 같을 때만 글자 크기를 쓴다 (실제 자료에서 항상 같음)
    sizes = (
        [pdfium.raw.FPDFText_GetFontSize(textpage.raw, i) for i in range(n)]
        if len(text) == n
        else None
    )
    lines: list[Line] = []
    buf: list[str] = []
    buf_sizes: list[float] = []
    chars = garbled = 0

    def flush() -> None:
        s = "".join(buf).strip()
        if s:
            size = statistics.median(buf_sizes) if buf_sizes else 0.0
            lines.append(Line(" ".join(s.split()), round(size, 1)))
        buf.clear()
        buf_sizes.clear()

    for i, c in enumerate(text):
        if c in "\r\n":
            flush()
            continue
        if c in NONCHARS:  # pdfium이 낱말 사이·줄 끝에 넣는 비문자 → 낱말에 붙어 검색이 안 됨
            continue
        buf.append(c)
        if not c.isspace():
            chars += 1
            garbled += _is_garbled(c)
            if sizes is not None and sizes[i] > 0:
                buf_sizes.append(sizes[i])
    flush()
    return lines, chars, garbled


def read_pages(pdf: pdfium.PdfDocument) -> list[PageLines]:
    out = []
    for i in range(len(pdf)):
        page = pdf[i]
        try:
            tp = page.get_textpage()
            try:
                lines, chars, garbled = _page_lines(tp)
            finally:
                tp.close()
        finally:
            page.close()
        out.append(PageLines(i + 1, tuple(lines), chars, garbled))
    return out


def read_toc(pdf: pdfium.PdfDocument, max_entries: int = 5000) -> list[TocEntry]:
    entries = []
    for item in pdf.get_toc(max_depth=8):
        dest = item.get_dest()
        index = dest.get_index() if dest is not None else None
        title = " ".join((item.get_title() or "").split())
        if index is None or not title:
            continue
        entries.append(TocEntry(item.level, title, index + 1))
        if len(entries) >= max_entries:
            break
    return entries
