"""열람 이미지 워터마크 (PRD 4.7 [P1], SECURITY.md 3절).

쪽 이미지를 보여 줄 때마다 메모리에서 '열람자 · 시각'을 옅게 비스듬히 반복해 찍는다.
- 저장된 이미지(암호화 blob)는 바꾸지 않는다. 디스크에 평문을 쓰지 않는다.
- 글 읽기를 방해하지 않게 옅은 회색·낮은 불투명도. 화면 캡처가 새어 나가면 누가 언제 봤는지 남는다.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ALPHA = 40  # 0~255 (옅게)
ANGLE = 28
# 작게·드물게 (2026-11-27 사용자: 크면 보기 안 좋음 — '넣을 수 있다' 정도로만)
FONT_RATIO = 0.009  # 이미지 긴 변 대비 글자 크기
GAP_X = 34  # 글자 크기의 몇 배만큼 가로로 띄우나
GAP_Y = 28  # 세로 간격 (글자 크기 배수)
_FONTS = ("arial.ttf", "segoeui.ttf", "malgun.ttf", "DejaVuSans.ttf")


@lru_cache(maxsize=8)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    windir = Path("C:/Windows/Fonts")
    for name in _FONTS:
        for cand in (windir / name, Path(name)):
            try:
                return ImageFont.truetype(str(cand), size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def stamp(image: bytes, text: str, *, fmt: str = "WEBP") -> bytes:
    """이미지에 text를 비스듬히 반복해 찍은 새 이미지 (같은 크기·형식)."""
    base = Image.open(io.BytesIO(image)).convert("RGBA")
    w, h = base.size
    size = max(9, int(max(w, h) * FONT_RATIO))
    font = _font(size)
    tile_w = int(draw_len(text, font) + size * GAP_X)
    tile_h = size * GAP_Y
    diag = int((w**2 + h**2) ** 0.5) + tile_w
    layer = Image.new("RGBA", (diag, diag), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for row, y in enumerate(range(0, diag, tile_h)):
        offset = (tile_w // 2) * (row % 2)  # 줄마다 엇갈리게
        for x in range(-offset, diag, tile_w):
            draw.text((x, y), text, font=font, fill=(90, 90, 90, ALPHA))
    layer = layer.rotate(ANGLE, resample=Image.Resampling.BICUBIC)
    left, top = (diag - w) // 2, (diag - h) // 2
    marked = Image.alpha_composite(base, layer.crop((left, top, left + w, top + h)))
    out = io.BytesIO()
    marked.convert("RGB").save(out, fmt, quality=88)
    return out.getvalue()


def draw_len(text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> float:
    return ImageDraw.Draw(Image.new("L", (1, 1))).textlength(text, font=font)
