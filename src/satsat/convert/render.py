"""PDF·이미지 → 페이지 이미지(WebP)와 썸네일. 모두 메모리에서 처리한다 (평문 파일 없음)."""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass

import pypdfium2 as pdfium
from PIL import Image, ImageOps

PAGE_DPI = 150
PAGE_MAX_EDGE = 2400  # 대형 도면·포스터 상한
THUMB_MAX_EDGE = 400
WEBP_QUALITY = 80
# 흰색에 가까운(밝기 < 기준) 픽셀 비율이 이보다 작으면 빈 페이지
_INK_LEVEL = 230
_BLANK_INK_RATIO = 0.0005


class PdfOpenError(RuntimeError):
    def __init__(self, message: str, *, password: bool) -> None:
        super().__init__(message)
        self.password = password


@dataclass(frozen=True)
class RenderedPage:
    page_no: int  # 1부터
    image: bytes  # WebP
    thumb: bytes  # WebP
    width: int
    height: int
    blank: bool
    text_chars: int | None  # PDF 텍스트 레이어 글자 수 (이미지 입력은 None)


def open_pdf(data: bytes) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        # FPDF_ERR_PASSWORD = 4. 암호는 시도하지 않는다 (우회 금지)
        if getattr(e, "err_code", None) == 4 or "password" in str(e).lower():
            raise PdfOpenError("암호가 걸린 PDF", password=True) from e
        raise PdfOpenError("PDF 열기 실패(손상 가능)", password=False) from e


def has_security_handler(pdf: pdfium.PdfDocument) -> bool:
    """권한 제한(소유자 암호 등)이 걸린 PDF인지. 열람은 되지만 점검 목록에 올린다."""
    return pdfium.raw.FPDF_GetSecurityHandlerRevision(pdf.raw) != -1


def _webp(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "WEBP", quality=WEBP_QUALITY, method=4)
    return buf.getvalue()


def is_blank(img: Image.Image) -> bool:
    small = img.convert("L")
    small.thumbnail((256, 256))
    hist = small.histogram()
    ink = sum(hist[:_INK_LEVEL])
    return ink / max(small.width * small.height, 1) < _BLANK_INK_RATIO


def _finish(img: Image.Image, page_no: int, text_chars: int | None) -> RenderedPage:
    if max(img.size) > PAGE_MAX_EDGE:
        img.thumbnail((PAGE_MAX_EDGE, PAGE_MAX_EDGE), Image.Resampling.LANCZOS)
    thumb = img.copy()
    thumb.thumbnail((THUMB_MAX_EDGE, THUMB_MAX_EDGE), Image.Resampling.LANCZOS)
    return RenderedPage(
        page_no=page_no,
        image=_webp(img),
        thumb=_webp(thumb),
        width=img.width,
        height=img.height,
        blank=is_blank(thumb),
        text_chars=text_chars,
    )


def render_pdf(pdf: pdfium.PdfDocument) -> Iterator[RenderedPage]:
    for i in range(len(pdf)):
        page = pdf[i]
        try:
            w, h = page.get_size()
            scale = min(PAGE_DPI / 72, PAGE_MAX_EDGE / max(w, h, 1))
            img = page.render(scale=scale, fill_color=(255, 255, 255, 255)).to_pil()
            textpage = page.get_textpage()
            try:
                chars = textpage.count_chars()
            finally:
                textpage.close()
        finally:
            page.close()
        yield _finish(img.convert("RGB"), i + 1, chars)


class ImageDecodeError(RuntimeError):
    """이미지를 해석할 수 없음 (손상, 지나치게 큰 이미지 등)."""


def render_image(data: bytes) -> RenderedPage:
    """jpg·png 원본 → 페이지 1장. 회전 정보(EXIF) 반영, 투명 배경은 흰색."""
    try:
        with Image.open(io.BytesIO(data)) as src:
            src.load()
            img = ImageOps.exif_transpose(src)
            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.getchannel("A"))
                img = bg
            else:
                img = img.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError) as e:
        raise ImageDecodeError("이미지 해석 실패(손상·과대 이미지 가능)") from e
    return _finish(img, 1, None)
