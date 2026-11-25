"""OCR 어댑터·채점 테스트 (합성 이미지만)."""

from __future__ import annotations

import io
import math
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from tests.fakes import FakeOllama
from tests.pdfmaker import FONT_PATH

from satsat.extract.ocr import (
    VlmOcr,
    WindowsOcr,
    _mean_prob,
    cer,
    char_bag_f1,
    edit_distance,
    insertion_ratio,
    token_recall,
)
from satsat.models import OllamaClient
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage


def test_edit_distance_and_cer() -> None:
    assert edit_distance("kitten", "sitting") == 3
    assert edit_distance("", "abc") == 3
    assert cer("가 나 다", "가나다") == 0.0  # 공백 무시
    assert cer("가나다라", "가나") == 0.5
    assert cer("", "") == 0.0 and cer("", "x") == 1.0
    assert cer("ＡＢ", "AB") == 0.0  # NFKC


def test_order_insensitive_metrics() -> None:
    assert char_bag_f1("가나다라", "다라가나") == 1.0
    assert cer("가나다라", "다라가나") > 0.5  # 순서 차이는 CER에서만 크게 잡힌다
    assert token_recall({"보안", "점검"}, {"점검", "기타"}) == 0.5
    assert token_recall(set(), set()) == 1.0
    assert insertion_ratio("가나", "가나다라마바") == 2.0


def test_mean_prob() -> None:
    assert _mean_prob(None) is None and _mean_prob([]) is None
    p = _mean_prob([{"logprob": math.log(0.5)}, {"logprob": math.log(0.5)}])
    assert p == pytest.approx(0.5)


def _synthetic_png(text: str) -> bytes:
    im = Image.new("RGB", (1000, 160), "white")
    font = ImageFont.truetype(str(FONT_PATH), 40)
    ImageDraw.Draw(im).text((20, 50), text, font=font, fill="black")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.skipif(sys.platform != "win32" or FONT_PATH is None, reason="Windows 전용")
def test_windows_ocr_reads_synthetic_korean(tmp_path: Path) -> None:
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    eng = WindowsOcr(storage)
    pages = eng.recognize([_synthetic_png("합성 시험 문장입니다 123"), _synthetic_png("")])
    assert cer("합성 시험 문장입니다 123", pages[0].text) < 0.15
    assert pages[1].text == "" and pages[0].confidence is None
    assert not any((storage.work_base).glob("job-*"))  # 작업 폴더는 지워진다
    assert eng.recognize([]) == []


def test_vlm_ocr_request_shape() -> None:
    with FakeOllama() as srv:
        eng = VlmOcr("vision-model", client=OllamaClient(srv.url))
        img = Image.new("RGB", (10, 10), "white")
        buf = io.BytesIO()
        img.save(buf, "WEBP")  # PNG가 아니어도 PNG로 바꿔 보낸다
        (page,) = eng.recognize([buf.getvalue()])
        _, body = srv.requests[-1]
    assert page.text == "답변"
    msg = body["messages"][0]
    assert "보이는 그대로" in msg["content"] and len(msg["images"]) == 1
    assert body["options"]["temperature"] == 0 and body["stream"] is False
