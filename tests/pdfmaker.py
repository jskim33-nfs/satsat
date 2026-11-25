"""테스트용 합성 PDF: 한글 텍스트 레이어가 있는 PDF를 pypdfium2로 만든다 (새 의존성 없음).

맑은 고딕(Windows 기본 글꼴)이 있어야 한다. 없으면 FONT_PATH가 None.
"""

from __future__ import annotations

import ctypes
import io
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

_CANDIDATES = (Path(r"C:\Windows\Fonts\malgun.ttf"),)
FONT_PATH = next((p for p in _CANDIDATES if p.exists()), None)
_FPDF_FONT_TRUETYPE = 2

# 페이지별 [(글자 크기, 텍스트), ...] — 위에서부터 차례로 놓는다
PageSpec = list[tuple[float, str]]


def make_text_pdf(path: Path, pages: list[PageSpec], size=(595, 842)) -> Path:
    if FONT_PATH is None:
        raise RuntimeError("한글 글꼴 없음")
    font_bytes = FONT_PATH.read_bytes()
    font_buf = (ctypes.c_uint8 * len(font_bytes)).from_buffer_copy(font_bytes)
    pdf = pdfium.PdfDocument.new()
    font = raw.FPDFText_LoadFont(pdf.raw, font_buf, len(font_bytes), _FPDF_FONT_TRUETYPE, 1)
    w, h = size
    for spec in pages:
        page = pdf.new_page(w, h)
        y = h - 60
        for font_size, text in spec:
            obj = raw.FPDFPageObj_CreateTextObj(pdf.raw, font, font_size)
            encoded = (text + "\x00").encode("utf-16-le")
            wide = ctypes.create_string_buffer(encoded, len(encoded))
            raw.FPDFText_SetText(obj, ctypes.cast(wide, ctypes.POINTER(ctypes.c_ushort)))
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 50, y)
            raw.FPDFPage_InsertObject(page.raw, obj)
            y -= font_size * 1.8
        raw.FPDFPage_GenerateContent(page.raw)
        page.close()
    buf = io.BytesIO()
    pdf.save(buf)
    raw.FPDFFont_Close(font)
    pdf.close()
    path.write_bytes(buf.getvalue())
    return path
