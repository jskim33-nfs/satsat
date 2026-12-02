"""extract 테스트: 제목 경로, 머리말·꼬리말 제거, 캡션, 청크, 노트, OCR 대상, 암호화 저장."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
from PIL import Image
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.convert import EngineResult, convert_job
from satsat.extract import Line, PageLines, TocEntry, build_chunks, extract_job
from satsat.extract import pipeline as ex
from satsat.extract.structure import MAX_CHARS, TARGET_CHARS, is_caption, running_lines
from satsat.ingest import process_pending, sync
from satsat.ingest.queue import FileJob
from satsat.pipeline import make_handler
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

needs_font = pytest.mark.skipif(FONT_PATH is None, reason="한글 글꼴 없음")


def P(no: int, *lines: tuple[float, str]) -> PageLines:  # noqa: N802 - 테스트 축약
    ls = tuple(Line(t, s) for s, t in lines)
    return PageLines(no, ls, sum(len(t.replace(" ", "")) for _, t in lines), 0)


BODY = "현장에서 채취한 시료는 밀봉하여 보관하고 채취 위치와 시각을 기록한다."


# ───────── 구조 규칙 ─────────


def test_heuristic_heading_path() -> None:
    pages = [
        P(1, (16, "제1장 개요"), (10, BODY), (13, "1.1 목적"), (10, BODY)),
        P(2, (10, BODY), (13, "1.2 범위"), (10, BODY), (16, "제2장 절차"), (10, BODY)),
    ]
    paths = [(c.page_no, c.heading_path) for c in build_chunks(pages)]
    assert paths == [
        (1, "제1장 개요"),
        (1, "제1장 개요 > 1.1 목적"),
        (2, "제1장 개요 > 1.1 목적"),
        (2, "제1장 개요 > 1.2 범위"),
        (2, "제2장 절차"),
    ]


def test_numbered_sentence_is_not_heading() -> None:
    pages = [P(1, (10, "Ⅰ. 총칙"), (10, "1. 현장에 도착하면 먼저 안전을 확인한다."), (10, BODY))]
    chunks = build_chunks(pages)
    assert {c.heading_path for c in chunks} == {"Ⅰ. 총칙"}  # 강한 번호 형식은 본문 크기여도 제목


def test_body_size_numbered_outline_with_sublist() -> None:
    # 한글 SOP 형태: 제목이 본문과 같은 크기이고 번호로만 구분, 절 안에 1부터 다시 시작하는 목록
    pages = [
        P(1, (18, "합성 표준작업절차"), (10, "1. 목적"), (10, BODY), (10, "2. 절차")),
        P(2, (10, "1. 장비 준비"), (10, "2. 시료 채취"), (10, "3. 밀봉 보관"), (10, BODY)),
        P(3, (10, "3. 기록"), (10, BODY), (10, "4. 참고"), (10, BODY)),
    ]
    paths = {c.heading_path for c in build_chunks(pages)}
    assert "합성 표준작업절차 > 3. 기록" in paths
    assert "합성 표준작업절차 > 4. 참고" in paths
    assert not any("시료 채취" in p or "장비 준비" in p for p in paths)  # 하위 목록은 제목 아님


def test_running_headers_footers_and_page_numbers_removed() -> None:
    pages = [
        P(n, (9, "합성 기관 표준작업절차서"), (10, f"{BODY} {n}쪽 내용"), (9, f"- {n} -"))
        for n in range(1, 7)
    ]
    assert running_lines(pages)
    texts = " ".join(c.text for c in build_chunks(pages))
    assert "표준작업절차서" not in texts and "- 3 -" not in texts
    assert "3쪽 내용" in texts


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("사진 3. 용융흔 단면", True),
        ("[그림 2-1] 시료 채취 위치", True),
        ("표 4 측정 결과", True),
        ("Fig. 5 Cross section", True),
        ("사진처럼 단면을 관찰한다", False),
        ("표시된 위치를 확인한다", False),
    ],
)
def test_caption_detection(text: str, expected: bool) -> None:
    assert is_caption(text) is expected


def test_caption_becomes_own_chunk_with_heading() -> None:
    pages = [P(1, (14, "제3장 관찰"), (10, BODY), (10, "사진 3. 단면 관찰 결과"), (10, BODY))]
    chunks = build_chunks(pages)
    caps = [c for c in chunks if c.chunk_type == "caption"]
    assert [(c.text, c.heading_path) for c in caps] == [("사진 3. 단면 관찰 결과", "제3장 관찰")]


def test_chunks_never_cross_pages_and_respect_size() -> None:
    long_line = (BODY + " ") * 40  # 약 1,600자 한 줄
    pages = [P(1, *[(10, BODY)] * 30), P(2, (10, long_line)), P(3, (10, "짧음"))]
    chunks = build_chunks(pages)
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    assert sum(c.page_no == 1 for c in chunks) >= 2  # 목표 길이에서 끊김
    assert all(len(c.text) <= TARGET_CHARS + len(BODY) + 1 for c in chunks if c.page_no == 1)
    assert [c.text for c in chunks if c.page_no == 3] == ["짧음"]  # 다른 페이지와 합치지 않음
    assert [c.seq for c in chunks] == list(range(len(chunks)))


def test_toc_headings_replace_heuristics() -> None:
    pages = [
        P(1, (20, "표지 제목"), (10, BODY)),
        P(2, (10, "2장 방법"), (20, "큰 글씨"), (10, BODY)),
    ]
    toc = [TocEntry(0, "1장 서론", 1), TocEntry(0, "2장 방법", 2), TocEntry(1, "2.1 장비", 2)]
    chunks = build_chunks(pages, toc)
    assert {c.heading_path for c in chunks if c.page_no == 1} == {"1장 서론"}
    # "2.1 장비"는 줄에 없어 페이지 시작에 적용, "2장 방법" 줄에서 단계 0으로 다시 설정
    assert {c.heading_path for c in chunks if c.page_no == 2} == {"2장 방법"}
    assert "큰 글씨" in chunks[-1].text  # 책갈피가 있으면 글자 크기로 제목을 추정하지 않음


def test_speaker_notes_chunk_on_its_slide() -> None:
    pages = [P(1, (24, "열폭주 개요")), P(2, (24, "가스 분석"))]
    chunks = build_chunks(pages, notes={2: "발표 시 그래프의 축 단위를 설명한다."})
    notes = [c for c in chunks if c.chunk_type == "notes"]
    assert [(c.page_no, c.text) for c in notes] == [(2, "발표 시 그래프의 축 단위를 설명한다.")]


# ───────── 추출 단계 (암호화 저장소) ─────────

_KEY = InMemoryKeyProvider()


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data", _KEY, require_encrypted_workdir=False)


@pytest.fixture
def conn(storage: Storage):
    c = storage.connect()
    yield c
    c.close()


def _job(path: Path, fmt: str) -> FileJob:
    return FileJob(1, path, fmt, hashlib.sha256(path.read_bytes()).hexdigest(), (), 1, 1)


SECRET = "합성비밀문장용융흔관찰"


@needs_font
def test_text_pdf_extracted_with_pages_and_encrypted(storage, conn, tmp_path: Path) -> None:
    pdf = make_text_pdf(
        tmp_path / "합성.pdf",
        [
            [(16, "제1장 시료 채취"), (10, f"{SECRET} 첫째 쪽 본문입니다.")],
            [(10, "둘째 쪽 본문은 시료 보관 방법을 설명합니다.")],
        ],
    )
    job = _job(pdf, "pdf")
    convert_job(storage, conn, job)
    out = extract_job(storage, conn, job.sha256)
    assert (out.pages, out.ocr_pages, out.cached) == (2, 0, False)
    rows = conn.execute(
        "SELECT page_no, heading_path, text FROM chunks WHERE sha256=? ORDER BY seq", (job.sha256,)
    ).fetchall()
    assert rows[0][:2] == (1, "제1장 시료 채취") and SECRET in rows[0][2]
    assert rows[-1][0] == 2
    assert extract_job(storage, conn, job.sha256).cached

    # PRD 완료 기준 12: DB 파일을 직접 열어도 원문이 보이지 않는다
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for f in storage.data_dir.glob("meta.db*"):
        raw = f.read_bytes()
        for enc in ("utf-8", "utf-16-le", "cp949"):
            assert SECRET.encode(enc) not in raw
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(storage.data_dir / "meta.db").execute("SELECT * FROM chunks").fetchall()


def test_image_only_pages_marked_for_ocr(storage, conn, tmp_path: Path) -> None:
    img = Image.new("RGB", (300, 200), "white")
    for x in range(20, 280):
        img.putpixel((x, 100), (0, 0, 0))
    scan = tmp_path / "스캔.pdf"
    img.save(scan, "PDF", save_all=True, append_images=[Image.new("RGB", (300, 200), "white")])
    job = _job(scan, "pdf")
    convert_job(storage, conn, job)
    out = extract_job(storage, conn, job.sha256)
    assert out.ocr_pages == 1  # 빈 페이지는 OCR 대상이 아님
    assert ex.FLAG_NEEDS_OCR in out.flags

    png = tmp_path / "사진.png"
    img.save(png)
    pjob = _job(png, "png")
    convert_job(storage, conn, pjob)
    assert extract_job(storage, conn, pjob.sha256).ocr_pages == 1


def test_extract_without_rendition_fails(storage, conn) -> None:
    with pytest.raises(ex.ExtractError):
        extract_job(storage, conn, "0" * 64)


@needs_font
def test_pipeline_handler_with_slide_notes(storage, conn, tmp_path: Path) -> None:
    src = tmp_path / "원본"
    src.mkdir()
    (src / "발표.pptx").write_bytes(b"PK\x03\x04")  # 내용은 가짜 변환기가 무시

    import zipfile

    with zipfile.ZipFile(src / "발표.pptx", "w") as z:
        z.writestr("ppt/presentation.xml", "<p/>")

    def fake(engine, s, out, wd, timeout):
        make_text_pdf(out, [[(24, "열폭주 개요")], [(24, "발생 가스")]], size=(960, 540))
        side = {
            "slides": [
                {"title": "열폭주 개요", "notes": "", "hidden": False},
                {"title": "발생 가스", "notes": "그래프 축 설명", "hidden": True},
            ]
        }
        return EngineResult(2, {"hidden_slides": 1}, side)

    sync(conn, (src,))
    report = process_pending(conn, make_handler(storage, conn, fake))
    assert report.done == 1
    notes = conn.execute("SELECT page_no, text FROM chunks WHERE chunk_type='notes'").fetchall()
    assert notes == [(2, "그래프 축 설명")]
    assert (
        conn.execute("SELECT notes FROM page_texts WHERE page_no=2").fetchone()[0]
        == "그래프 축 설명"
    )


def test_numeric_table_rows_are_not_running_headers() -> None:
    """표의 숫자 행은 여러 쪽에 반복돼도 지우지 않는다 (숫자 → '#' 키가 같아지는 문제)."""
    rows = lambda n: [(10, f"{170 + n + i}") for i in range(5)]  # noqa: E731 - 숫자뿐인 행
    pages = [
        P(n, (10, "합계"), (10, f"{n} 27 2 25"), *rows(n), (9, f"- {n} -")) for n in range(1, 7)
    ]
    texts = " ".join(c.text for c in build_chunks(pages))
    assert "3 27 2 25" in texts
    assert all(str(v) in texts.split() for v in (171, 173, 175, 179))  # 가운데 숫자 행 보존
    assert "- 3 -" not in texts  # 끝줄 쪽 번호는 여전히 지움
    assert "합계" not in texts  # 글자가 있는 반복 줄은 여전히 머리말로 본다


@needs_font
def test_index_reextracts_docs_from_old_extract_version(storage, conn, tmp_path: Path) -> None:
    from satsat.index import KoreanTokenizer
    from satsat.pipeline import reextract_stale

    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(src / "a.pdf", [[(10, "첫째 문서 본문입니다.")]])
    make_text_pdf(src / "b.pdf", [[(10, "둘째 문서 본문입니다.")]])
    tok = KoreanTokenizer()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).done == 2
    assert reextract_stale(storage, conn, tok) == (0, 0)  # 모두 최신 버전

    old = conn.execute("SELECT sha256 FROM extractions ORDER BY sha256").fetchone()[0]
    with conn:
        conn.execute("UPDATE extractions SET extract_version = 0 WHERE sha256=?", (old,))
    assert reextract_stale(storage, conn, tok) == (1, 0)
    versions = {r[0] for r in conn.execute("SELECT extract_version FROM extractions")}
    assert versions == {ex.EXTRACT_VERSION}
    untokenized = conn.execute(
        "SELECT COUNT(*) FROM chunks c LEFT JOIN chunk_tokens t ON t.chunk_id = c.id "
        "WHERE t.chunk_id IS NULL"
    ).fetchone()[0]
    assert untokenized == 0


class _FakeTextPage:
    def __init__(self, text: str) -> None:
        self.text = text

    def get_text_range(self) -> str:
        return self.text

    def count_chars(self) -> int:
        return -1  # 글자 크기는 쓰지 않게


def test_pdf_nonchar_dropped() -> None:
    """pdfium이 공백 앞에 끼우는 U+FFFE가 낱말에 붙지 않는다 (행안부 피해조사 PDF)."""
    from satsat.extract.pdftext import _page_lines

    lines, chars, garbled = _page_lines(_FakeTextPage("작성￾ 배경￾\r\n조사￿ 개요"))
    assert [ln.text for ln in lines] == ["작성 배경", "조사 개요"]
    assert garbled == 0 and chars == 8


def test_short_heading_like_cells_join_one_chunk() -> None:
    """표 칸이 글자 크기로 제목처럼 보여도 한 줄짜리 조각을 만들지 않는다 (2026-12-02).
    '주무관 홍길동' 같은 2토큰 조각은 BM25 길이 보정으로 부풀어 사람 이름 질의를 가렸다."""
    pages = [
        P(1, (16, "담당자"), (16, "과장 가나다"), (16, "주무관 라마바"), (16, "연락처"),
          (10, "000-000-0000"), (16, "제1장 개요"), (10, BODY)),
    ]  # fmt: skip
    chunks = build_chunks(pages)
    texts = [c.text for c in chunks]
    assert not any(t == "주무관 라마바" for t in texts)
    assert any("주무관 라마바" in t and "연락처" in t for t in texts)
    assert all(len(c.text) >= 10 for c in chunks)
