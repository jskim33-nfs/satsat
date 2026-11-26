"""OCR 단계 테스트 (합성 자료·가짜 엔진): 대상, 교차 확인, 이어 하기, 재추출 복원, 검색·화면."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.config import Settings
from satsat.domain.models import Glossary
from satsat.extract import extract_job
from satsat.extract.ocr import OcrError, OcrPage
from satsat.extract.ocrjob import (
    FLAG_CHECK_FAILED,
    FLAG_LOW_AGREEMENT,
    FLAG_REPEAT_TRIMMED,
    apply_ocr,
    clean_vlm_text,
    judge,
    ocr_pages,
    ocr_summary,
    pending_pages,
    refresh_checks,
    split_ocr_text,
)
from satsat.index import KoreanTokenizer, load_lexical
from satsat.index.lexical import update_tokens
from satsat.ingest import process_pending, sync
from satsat.models.base import ModelError
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider, SearchRequest
from satsat.security import auth
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage
from satsat.web.app import AppContext, create_app

READ = "냉각수 순환 펌프 점검 기록 zqxv"
OTHER = "전혀 다른 글자 ㅁㅁㅁ 9876 " * 4  # 50자 이상이어야 일치도를 따진다


class FakeEngine:
    def __init__(self, name: str, text: str = READ, *, fail: bool = False) -> None:
        self.name = name
        self.text = text
        self.fail = fail
        self.images: list[bytes] = []

    def recognize(self, images):  # noqa: ANN001
        if self.fail:
            raise ModelError("가짜 실패") if self.name == "vlm" else OcrError("가짜 실패")
        self.images.extend(images)
        return [OcrPage(self.text, 0.9) for _ in images]


def _scan_like(path: Path, fmt: str) -> None:
    """글자 레이어 없는 '스캔' 이미지 (빈 페이지로 판정되지 않게 도형을 그린다)."""
    im = Image.new("RGB", (600, 800), "white")
    ImageDraw.Draw(im).rectangle((50, 50, 550, 300), outline="black", width=8, fill="gray")
    im.save(path, fmt)


@pytest.fixture(scope="module")
def tok() -> KoreanTokenizer:
    return KoreanTokenizer()


@pytest.fixture
def env(tmp_path: Path, tok):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(src / "운영 기준.pdf", [[(10, "정기 점검 일정은 분기마다 갱신한다.")]])
    _scan_like(src / "스캔 문서.pdf", "PDF")
    _scan_like(src / "현장 사진.png", "PNG")
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    yield storage, conn
    conn.close()


def _run(storage, conn, tok, vlm=None, check=None, **kw):  # noqa: ANN001
    return ocr_pages(
        storage, conn, vlm or FakeEngine("vlm"), "v1", check,
        after_doc=lambda s: update_tokens(conn, tok, sha=s), **kw,
    )  # fmt: skip


def test_only_textless_pages_are_read_and_become_searchable(env, tok) -> None:
    storage, conn = env
    assert len(pending_pages(conn)) == 2  # 스캔 PDF 1쪽 + 이미지 1장, 글자 PDF는 제외
    vlm = FakeEngine("vlm")
    rep = _run(storage, conn, tok, vlm, FakeEngine("check"))
    assert (rep.done, rep.failed, rep.low_agreement, len(rep.docs)) == (2, 0, 0, 2)
    assert all(img[:8] == b"\x89PNG\r\n\x1a\n" for img in vlm.images)  # 메모리에서 PNG로
    widths = sorted(Image.open(io.BytesIO(b)).width for b in vlm.images)
    assert widths[0] == 600 and widths[1] > 1500  # 이미지는 그대로, PDF는 200 DPI로 새로 렌더링
    rows = conn.execute("SELECT agreement, flags, check_text FROM page_ocr").fetchall()
    assert all(r[0] == 1.0 and json.loads(r[1]) == [] and r[2] == READ for r in rows)
    assert conn.execute("SELECT COUNT(*) FROM chunks WHERE chunk_type='ocr'").fetchone()[0] == 2
    assert ocr_summary(conn) == {"target": 2, "done": 2, "low_agreement": 0}
    assert _run(storage, conn, tok).done == 0  # 다시 하지 않음

    p = LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([]))
    hits = p.search(SearchRequest("순환 펌프"))
    assert len(hits) == 2 and all(h.snippet_source == "ocr" for h in hits)
    assert p.search(SearchRequest("분기 점검"))[0].snippet_source == "text"


def test_low_agreement_and_check_failure_are_flagged(env, tok) -> None:
    storage, conn = env
    rep = _run(storage, conn, tok, check=FakeEngine("check", OTHER), limit=1)
    assert rep.low_agreement == 1
    agree, flags = conn.execute("SELECT agreement, flags FROM page_ocr").fetchone()
    assert agree < 0.5 and FLAG_LOW_AGREEMENT in json.loads(flags)
    rep = _run(storage, conn, tok, check=FakeEngine("check", fail=True))
    assert rep.done == 1  # 교차 확인이 실패해도 판독은 저장
    row = conn.execute("SELECT agreement, flags FROM page_ocr WHERE agreement IS NULL").fetchone()
    assert json.loads(row[1]) == [FLAG_CHECK_FAILED]

    # 다음 실행: 실패했던 쪽만 교차 확인을 다시 하고, 주 엔진은 다시 돌리지 않는다
    check = FakeEngine("check")
    assert refresh_checks(storage, conn, check) == 1 and len(check.images) == 1
    flags = [json.loads(r[0]) for r in conn.execute("SELECT flags FROM page_ocr")]
    assert FLAG_CHECK_FAILED not in sum(flags, []) and refresh_checks(storage, conn, check) == 0


def test_agreement_ignored_for_short_text() -> None:
    assert judge("짧은 표기", "다름", checked=True, trimmed=False)[1] == []  # 일치도는 기록만
    assert judge("짧은 표기", "다름", checked=True, trimmed=False)[0] < 0.5
    assert judge(READ, OTHER, checked=True, trimmed=True)[1] == [
        FLAG_REPEAT_TRIMMED, FLAG_LOW_AGREEMENT,
    ]  # fmt: skip
    assert judge(READ, None, checked=False, trimmed=False) == (None, [])


def test_stop_then_resume(env, tok) -> None:
    storage, conn = env
    calls = {"n": 0}

    def stop_after_one() -> bool:
        calls["n"] += 1
        return conn.execute("SELECT COUNT(*) FROM page_ocr").fetchone()[0] >= 1

    assert _run(storage, conn, tok, should_stop=stop_after_one).done == 1
    assert _run(storage, conn, tok).done == 1
    assert len(pending_pages(conn)) == 0


def test_engine_failures_are_retried_later_or_abort(env, tok, monkeypatch) -> None:
    storage, conn = env
    # 연속 실패 기준(3)에 못 미치면 실패로 세고 넘어간다 → 다음 실행 때 다시 대상
    rep = _run(storage, conn, tok, vlm=FakeEngine("vlm", fail=True))
    assert (rep.done, rep.failed) == (0, 2)
    assert len(pending_pages(conn)) == 2
    monkeypatch.setattr("satsat.extract.ocrjob.MAX_CONSECUTIVE_FAILURES", 2)
    with pytest.raises(OcrError):  # 모델 서버가 죽은 경우: 수천 쪽을 헛돌지 않고 멈춘다
        _run(storage, conn, tok, vlm=FakeEngine("vlm", fail=True))
    assert conn.execute("SELECT COUNT(*) FROM page_ocr").fetchone()[0] == 0


def test_reextraction_restores_ocr_chunks(env, tok) -> None:
    storage, conn = env
    _run(storage, conn, tok)
    sha = conn.execute("SELECT sha256 FROM page_ocr LIMIT 1").fetchone()[0]
    conn.execute("DELETE FROM extractions WHERE sha256=?", (sha,))
    conn.commit()
    extract_job(storage, conn, sha)
    n = conn.execute(
        "SELECT COUNT(*) FROM chunks WHERE sha256=? AND chunk_type='ocr'", (sha,)
    ).fetchone()[0]
    assert n == 1
    assert apply_ocr(conn, sha) == 1  # 몇 번 불러도 중복되지 않음


def test_page_api_shows_ocr_separately(env, tok) -> None:
    storage, conn = env
    _run(storage, conn, tok, check=FakeEngine("check", OTHER))
    auth.add_user(conn, "reviewer", "합성-비밀번호-1234")
    provider = LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([]))
    ctx = AppContext(Settings(data_dir=storage.data_dir), storage, conn, provider)
    client = TestClient(create_app(ctx), base_url="https://testserver")
    body = {"username": "reviewer", "password": "합성-비밀번호-1234"}
    client.post("/api/login", json=body, headers={"X-Satsat": "1"})
    hit = client.get("/api/search", params={"q": "순환 펌프"}).json()["hits"][0]
    assert hit["snippet_source"] == "ocr"
    page = client.get(f"/api/page/{hit['doc_id']}/{hit['page_no']}").json()
    assert page["ocr"]["text"] == READ and page["ocr"]["low_agreement"] is True
    assert page["text"] != READ  # 원문 칸과 섞이지 않는다
    text_doc = next(x for x in provider.search(SearchRequest("분기 점검")))
    assert client.get(f"/api/page/{text_doc.doc_id}/1").json()["ocr"] is None


def test_clean_vlm_text() -> None:
    raw = "```\n# 제목\n| 항목 | 값 |\n|---|---|\n| **온도** | 30 |\n" + "반복\n" * 4 + "끝\n```"
    text, trimmed = clean_vlm_text(raw)
    assert text.splitlines() == ["제목", "항목 값", "온도 30", "반복", "반복", "끝"]
    assert trimmed and FLAG_REPEAT_TRIMMED
    assert clean_vlm_text("") == ("", False)


def test_split_ocr_text() -> None:
    assert split_ocr_text("") == []
    assert split_ocr_text("짧은 줄\n둘째 줄") == ["짧은 줄 둘째 줄"]
    parts = split_ocr_text("\n".join(["가나다라마바사 " * 10] * 20))
    assert len(parts) > 1 and all(len(p) <= 1000 for p in parts)
