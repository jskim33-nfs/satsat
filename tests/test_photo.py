"""사진으로 검색 (D-44): 사진 정리(크기·메타데이터), 검색어 만들기, 웹 엔드포인트."""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image
from tests.test_web import H, _login, client, ctx  # noqa: F401 (픽스처)

from satsat.models.base import ModelError, ModelResult
from satsat.search.photo import (
    MAX_EDGE,
    PhotoError,
    _parse,
    normalize_photo,
    photo_query,
)
from satsat.security import auth


def _jpeg(w: int = 2400, h: int = 1200, *, exif: bool = False) -> bytes:
    im = Image.new("RGB", (w, h), (200, 80, 40))
    out = io.BytesIO()
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "합성카메라"  # Make
        ex[0x0112] = 6  # 회전 90도 (휴대폰 세로 사진)
        im.save(out, "JPEG", exif=ex)
    else:
        im.save(out, "JPEG")
    return out.getvalue()


class _FakeChat:
    model_id = "fake:vlm"
    is_external = False

    def __init__(self, reply: str = '{"kind": "장면", "text": "", "query": "접근 제어 정책 표"}'):
        self.reply = reply
        self.calls: list[tuple[list, list]] = []

    def generate(self, messages, *, images=None, schema=None) -> ModelResult:
        self.calls.append((list(messages), list(images or [])))
        return ModelResult(self.reply, self.model_id)


def test_normalize_shrinks_and_drops_metadata() -> None:
    out = normalize_photo(_jpeg(exif=True))
    with Image.open(io.BytesIO(out)) as im:
        assert im.format == "JPEG"
        assert max(im.size) == MAX_EDGE
        assert im.size == (800, 1600)  # 회전 정보를 반영해 세운 뒤
        assert not im.getexif()  # 카메라·위치 정보는 남지 않는다
    png = io.BytesIO()
    Image.new("RGBA", (40, 30)).save(png, "PNG")
    with Image.open(io.BytesIO(normalize_photo(png.getvalue()))) as im:
        assert im.size == (40, 30) and im.mode == "RGB"  # 작은 사진은 키우지 않음


def test_normalize_rejects_non_images() -> None:
    for bad in (b"", b"not an image", b"%PDF-1.7 ..."):
        with pytest.raises(PhotoError):
            normalize_photo(bad)


def test_parse_model_reply() -> None:
    assert _parse('{"kind": "문서", "text": "제목", "query": "  2023년  호우 피해 "}') == (
        "문서",
        "2023년 호우 피해",
    )
    assert _parse('{"kind": "모름", "text": "글자만", "query": ""}') == ("장면", "글자만")
    assert _parse("검색어 한 줄\n둘째 줄") == ("장면", "검색어 한 줄")
    assert len(_parse(json.dumps({"query": "가" * 500}))[1]) == 120


def test_photo_query_sends_image_and_pack_hint() -> None:
    chat = _FakeChat()
    img = normalize_photo(_jpeg())
    res = photo_query(chat, img, pack_hint="분야 안내 문장")
    assert res.query == "접근 제어 정책 표" and res.kind == "장면"
    ((messages, images),) = chat.calls
    assert images == [img]
    assert "분야 안내 문장" in messages[-1]["content"]
    with pytest.raises(ModelError):
        photo_query(_FakeChat('{"kind": "장면", "text": "", "query": ""}'), img)
    ext = _FakeChat()
    ext.is_external = True
    with pytest.raises(ModelError):  # 외부 모델로는 사진을 보내지 않음
        photo_query(ext, img)
    assert ext.calls == []


def test_photo_query_endpoint(client, ctx) -> None:  # noqa: F811
    """로그인·CSRF 필요, 모델이 없으면 503, 잘못된 사진 400, 너무 크면 413, 감사 로그엔 사실만."""
    photo = _jpeg()
    hdr = {**H, "Content-Type": "image/jpeg"}
    assert client.post("/api/photo-query", content=photo, headers=hdr).status_code == 401
    _login(client)
    assert client.get("/api/me").json()["photo"] is False
    assert client.post("/api/photo-query", content=photo, headers=hdr).status_code == 503
    ctx.chat = _FakeChat()
    ctx.photo_prompt = "팩 안내"
    assert client.get("/api/me").json()["photo"] is True
    assert client.post("/api/photo-query", content=photo,
                       headers={"Content-Type": "image/jpeg"}).status_code == 403  # fmt: skip
    r = client.post("/api/photo-query", content=photo, headers=hdr)
    assert r.status_code == 200, r.text
    assert r.json()["query"] == "접근 제어 정책 표" and r.json()["kind"] == "장면"
    ((messages, images),) = ctx.chat.calls
    assert "팩 안내" in messages[-1]["content"]
    with Image.open(io.BytesIO(images[0])) as im:
        assert max(im.size) <= MAX_EDGE  # 모델에는 줄인 사진만
    rows = ctx.conn.execute(
        "SELECT target FROM audit_log WHERE action='photo' AND username='reviewer'"
    ).fetchall()
    assert rows == [(None,)]
    assert client.post("/api/photo-query", content=b"zz", headers=hdr).status_code == 400
    assert client.post("/api/photo-query", content=b"", headers=hdr).status_code == 400
    big = b"0" * 15_000_001
    assert client.post("/api/photo-query", content=big, headers=hdr).status_code == 413
    ctx.chat.is_external = True
    assert client.get("/api/me").json()["photo"] is False
    assert client.post("/api/photo-query", content=photo, headers=hdr).status_code == 503


def test_photo_query_rate_limited(client, ctx) -> None:  # noqa: F811
    _login(client)
    ctx.chat = _FakeChat()
    ctx.limiter = auth.RateLimiter({"photo": 2})
    hdr = {**H, "Content-Type": "image/jpeg"}
    codes = [client.post("/api/photo-query", content=_jpeg(40, 40), headers=hdr).status_code
             for _ in range(3)]  # fmt: skip
    assert codes == [200, 200, 429]
