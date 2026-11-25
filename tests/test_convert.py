"""convert 테스트: PDF·이미지 렌더링, 변환기 순서(D-12), 쪽수 검사, 캐시, 암호화 저장, 실패 목록.

Office 변환기는 가짜로 바꿔 끼운다. 실제 한글·PowerPoint·Excel 테스트는 SATSAT_TEST_OFFICE=1일 때만.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw

from satsat.convert import (
    ConvertError,
    EngineResult,
    ProtectedDocumentError,
    check_page_count,
    convert_job,
    list_failures,
    list_quality_issues,
    make_handler,
)
from satsat.convert import pipeline as pl
from satsat.convert.render import PdfOpenError, open_pdf
from satsat.ingest import PermanentError, process_pending, sync
from satsat.ingest.queue import FileJob
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

# ───────── 합성 자료 ─────────


def _inked(size=(400, 300), seed: int = 0) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for i in range(6):
        y = 30 + i * 40 + seed
        d.rectangle([20, y, 360, y + 12], fill="black")
    return img


def make_image_pdf(path: Path, pages: list[Image.Image]) -> Path:
    """텍스트 레이어 없는(스캔 같은) PDF."""
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:], resolution=72)
    return path


def make_png(path: Path) -> Path:
    img = _inked().convert("RGBA")
    img.putpixel((0, 0), (0, 0, 0, 0))
    img.save(path, "PNG")
    return path


def make_rotated_jpeg(path: Path) -> Path:
    img = _inked((400, 200))
    exif = Image.Exif()
    exif[0x0112] = 6  # 90도 회전해서 보여야 함
    img.save(path, "JPEG", exif=exif)
    return path


def _job(path: Path, fmt: str, *, flags: tuple[str, ...] = ()) -> FileJob:
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return FileJob(1, path, fmt, sha, flags, 1, 1)


class FakeConverters:
    """engine별 동작을 정해 두는 가짜 변환기. 호출 기록을 남긴다."""

    def __init__(self, plan: dict[str, object]) -> None:
        self.plan = plan
        self.calls: list[tuple[str, Path, Path]] = []

    def __call__(self, engine, src, out, workdir, timeout):
        self.calls.append((engine, src, workdir))
        action = self.plan[engine]
        if isinstance(action, Exception):
            raise action
        pages, native = action
        make_image_pdf(out, [_inked(seed=i % 5) for i in range(pages)])
        return EngineResult(native, {"hidden_slides": 0})


_KEY = InMemoryKeyProvider()


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data", _KEY, require_encrypted_workdir=False)


@pytest.fixture
def conn(storage: Storage):
    c = storage.connect()
    yield c
    c.close()


@pytest.fixture
def src(tmp_path: Path) -> Path:
    root = tmp_path / "원본"
    root.mkdir()
    return root


def _rendition(conn, sha: str):
    return conn.execute(
        "SELECT engine, page_count, native_pages, flags, pdf_id FROM renditions WHERE sha256=?",
        (sha,),
    ).fetchone()


# ───────── PDF·이미지 ─────────


def test_pdf_pages_rendered_and_encrypted(storage, conn, src: Path) -> None:
    pdf = make_image_pdf(
        src / "스캔.pdf", [_inked(), Image.new("RGB", (400, 300), "white"), _inked()]
    )
    job = _job(pdf, "pdf")
    out = convert_job(storage, conn, job)
    assert (out.engine, out.page_count, out.cached) == ("pdf", 3, False)
    assert pl.FLAG_NO_TEXT in out.flags  # 글자 레이어 없음 → OCR 대상
    blanks = [r[0] for r in conn.execute("SELECT blank FROM pages ORDER BY page_no")]
    assert blanks == [0, 1, 0]

    row = _rendition(conn, job.sha256)
    assert storage.blobs.get(row[4]) == pdf.read_bytes()
    image_id, thumb_id, w, h = conn.execute(
        "SELECT image_id, thumb_id, width, height FROM pages WHERE page_no=1"
    ).fetchone()
    page = Image.open(io.BytesIO(storage.blobs.get(image_id)))
    assert page.format == "WEBP" and page.size == (w, h)
    assert abs(w - 400 * 150 / 72) <= 1  # 150 DPI
    assert max(Image.open(io.BytesIO(storage.blobs.get(thumb_id))).size) <= 400

    # 저장소 파일에는 PDF·WebP 서명이 보이지 않는다 (PRD 완료 기준 12)
    for f in (storage.data_dir / "blobs").rglob("*.bin"):
        raw = f.read_bytes()
        assert b"%PDF" not in raw and b"WEBP" not in raw and b"RIFF" not in raw


def test_png_and_jpeg_become_single_page(storage, conn, src: Path) -> None:
    png = convert_job(storage, conn, _job(make_png(src / "사진.png"), "png"))
    assert (png.engine, png.page_count) == ("image", 1)
    job = _job(make_rotated_jpeg(src / "현장.jpg"), "jpg")
    convert_job(storage, conn, job)
    w, h = conn.execute("SELECT width, height FROM pages WHERE sha256=?", (job.sha256,)).fetchone()
    assert (w, h) == (200, 400)  # EXIF 회전 반영
    assert _rendition(conn, job.sha256)[4] is None  # 이미지는 PDF를 만들지 않음


def test_broken_files_are_permanent_failures(storage, conn, src: Path) -> None:
    bad_pdf = src / "깨짐.pdf"
    bad_pdf.write_bytes(b"%PDF-1.7\nbroken")
    with pytest.raises(PermanentError):
        convert_job(storage, conn, _job(bad_pdf, "pdf"))
    bad_png = src / "깨짐.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
    with pytest.raises(PermanentError):
        convert_job(storage, conn, _job(bad_png, "png"))


def test_password_pdf_is_detected_not_bypassed(monkeypatch) -> None:
    def fake_doc(_data):
        raise pdfium.PdfiumError("Incorrect password error.", err_code=4)

    monkeypatch.setattr(pdfium, "PdfDocument", fake_doc)
    with pytest.raises(PdfOpenError) as e:
        open_pdf(b"%PDF-")
    assert e.value.password


# ───────── 변환기 순서·쪽수 검사 ─────────


@pytest.fixture
def hwp(src: Path) -> Path:
    p = src / "보고서.hwp"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + os.urandom(2000))
    return p


def test_primary_engine_used(storage, conn, hwp: Path) -> None:
    fake = FakeConverters({"hancom": (4, 4), "libreoffice": AssertionError("호출 금지")})
    out = convert_job(storage, conn, _job(hwp, "hwp"), fake)
    assert (out.engine, out.page_count) == ("hancom", 4)
    assert set(out.flags) == {pl.FLAG_NO_TEXT}  # 가짜 PDF는 이미지뿐 (쪽수·대체 경로 표시 없음)
    engine, src_copy, workdir = fake.calls[0]
    # 변환기는 작업 폴더 안의 사본만 받는다 (원본 옆에 파일이 생기지 않게)
    assert src_copy.parent == workdir and src_copy != hwp
    assert not workdir.exists()  # 작업 후 삭제
    assert sorted(p.name for p in hwp.parent.iterdir()) == ["보고서.hwp"]


def test_fallback_to_libreoffice_is_flagged(storage, conn, hwp: Path) -> None:
    fake = FakeConverters({"hancom": ConvertError("hancom 시간 초과"), "libreoffice": (5, None)})
    out = convert_job(storage, conn, _job(hwp, "hwp"), fake)
    assert out.engine == "libreoffice"
    assert {pl.FLAG_FALLBACK, pl.FLAG_PAGES_UNVERIFIED} <= set(out.flags)
    assert [c[0] for c in fake.calls] == ["hancom", "libreoffice"]


def test_protected_document_not_retried_with_other_engine(storage, conn, hwp: Path) -> None:
    fake = FakeConverters({"hancom": ProtectedDocumentError("암호"), "libreoffice": (1, None)})
    with pytest.raises(PermanentError):
        convert_job(storage, conn, _job(hwp, "hwp"), fake)
    assert [c[0] for c in fake.calls] == ["hancom"]


def test_garbage_page_count_rejected(storage, conn, hwp: Path) -> None:
    # Q1: 확장 없는 LibreOffice가 원본보다 훨씬 많은 쪽의 쓰레기 PDF를 만든 경우
    fake = FakeConverters({"hancom": (40, 3), "libreoffice": (3, None)})
    out = convert_job(storage, conn, _job(hwp, "hwp"), fake)
    assert out.engine == "libreoffice"
    fake2 = FakeConverters({"hancom": (40, 3), "libreoffice": ConvertError("libreoffice 실패")})
    other = hwp.with_name("다른.hwp")
    other.write_bytes(hwp.read_bytes() + b"x")
    with pytest.raises(PermanentError, match="쪽수 상식 밖"):
        convert_job(storage, conn, _job(other, "hwp"), fake2)


def test_small_page_mismatch_flagged(storage, conn, hwp: Path) -> None:
    out = convert_job(storage, conn, _job(hwp, "hwp"), FakeConverters({"hancom": (5, 4)}))
    assert pl.FLAG_PAGES_MISMATCH in out.flags


@pytest.mark.parametrize(("pages", "native"), [(0, None), (pl.MAX_PAGES + 1, None), (31, 10)])
def test_check_page_count_rejects(pages: int, native: int | None) -> None:
    with pytest.raises(ConvertError):
        check_page_count(pages, native)


def test_cache_by_content_hash(storage, conn, hwp: Path) -> None:
    fake = FakeConverters({"hancom": (2, 2)})
    job = _job(hwp, "hwp")
    convert_job(storage, conn, job, fake)
    again = convert_job(storage, conn, job, fake)
    assert again.cached and len(fake.calls) == 1


# ───────── 암호 문서 사전 판별 ─────────


def _ole_with_stream(path: Path, name: str, offset: int) -> Path:
    body = bytearray(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 4000)
    enc = name.encode("utf-16-le")
    body[offset : offset + len(enc)] = enc
    path.write_bytes(bytes(body))
    return path


def test_encrypted_ooxml_skipped_without_conversion(storage, conn, src: Path) -> None:
    enc = _ole_with_stream(src / "암호.pptx", "EncryptionInfo", 1024 + 128)
    fake = FakeConverters({"powerpoint": AssertionError("호출 금지")})
    with pytest.raises(PermanentError, match="암호"):
        convert_job(storage, conn, _job(enc, "ppt", flags=("encrypted_suspect",)), fake)
    assert fake.calls == []
    # 디렉터리 정렬 위치가 아니면(본문 속 글자) 암호로 보지 않는다
    assert not pl.ole_protected(_ole_with_stream(src / "보통.ppt", "EncryptionInfo", 1024 + 3))


# ───────── ingest 큐와 연결 ─────────


def test_end_to_end_with_queue(storage, conn, src: Path, monkeypatch) -> None:
    make_image_pdf(src / "a.pdf", [_inked()])
    make_png(src / "b.png")
    (src / "c.pdf").write_bytes(b"%PDF-1.7\nbroken")
    (src / "d.hwp").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x01" * 600)
    before = {p.name: p.stat().st_mtime_ns for p in src.iterdir()}
    sync(conn, (src,))
    fake = FakeConverters({"hancom": ConvertError("x"), "libreoffice": (2, None)})
    report = process_pending(conn, make_handler(storage, conn, fake))
    assert (report.done, report.failed) == (3, 1)

    failures = list_failures(conn)
    assert [(f.rel_path, f.format) for f in failures] == [("c.pdf", "pdf")]
    assert "PDF" in failures[0].error
    issues = {q.rel_path: q.flags for q in list_quality_issues(conn)}
    assert pl.FLAG_FALLBACK in issues["d.hwp"]
    assert {p.name: p.stat().st_mtime_ns for p in src.iterdir()} == before  # 원본 불변
    assert not any(storage.work_base.glob("job-*"))


# ───────── 실제 Office (선택 실행) ─────────

office = pytest.mark.skipif(
    os.environ.get("SATSAT_TEST_OFFICE") != "1", reason="SATSAT_TEST_OFFICE=1일 때만 실행"
)


@office
def test_real_powerpoint_and_excel(storage, conn, src: Path) -> None:
    import win32com.client as win32

    pptx = src / "합성발표.pptx"
    app = win32.DispatchEx("PowerPoint.Application")
    pres = app.Presentations.Add(False)
    for i in range(3):
        slide = pres.Slides.Add(i + 1, 2)  # ppLayoutText
        slide.Shapes(1).TextFrame.TextRange.Text = f"합성 슬라이드 {i + 1}"
    pres.Slides(2).SlideShowTransition.Hidden = -1
    notes = pres.Slides(3).NotesPage.Shapes.Placeholders(2)
    notes.TextFrame.TextRange.Text = "합성 발표자 노트"
    pres.SaveAs(str(pptx))
    pres.Close()
    del slide, notes, pres  # Quit 뒤에 참조가 해제되면 RPC_E_DISCONNECTED
    if app.Presentations.Count == 0:
        app.Quit()
    del app

    xlsx = src / "합성표.xlsx"
    xl = win32.DispatchEx("Excel.Application")
    xl.DisplayAlerts = False
    wb = xl.Workbooks.Add()
    ws = wb.Worksheets(1)
    for r in range(1, 21):
        ws.Cells(r, 1).Value = f"합성 물질 {r}"
        ws.Cells(r, 2).Value = r * 1.5
    wb.SaveAs(str(xlsx), 51)
    wb.Close(False)
    del ws, wb
    xl.Quit()
    del xl

    p = convert_job(storage, conn, _job(pptx, "pptx"), pl.Converters(storage))
    assert (p.engine, p.page_count) == ("powerpoint", 3)  # 숨긴 슬라이드 포함
    assert pl.FLAG_PAGES_MISMATCH not in p.flags and pl.FLAG_NO_TEXT not in p.flags
    sidecar_id = conn.execute("SELECT sidecar_id FROM renditions WHERE engine='powerpoint'")
    side = json.loads(storage.blobs.get(sidecar_id.fetchone()[0]))
    assert [s["hidden"] for s in side["slides"]] == [False, True, False]
    assert [s["notes"] for s in side["slides"]] == ["", "", "합성 발표자 노트"]
    assert side["slides"][0]["title"] == "합성 슬라이드 1"
    x = convert_job(storage, conn, _job(xlsx, "xlsx"), pl.Converters(storage))
    assert x.engine == "excel" and x.page_count >= 1
    assert sorted(f.name for f in src.iterdir()) == ["합성발표.pptx", "합성표.xlsx"]
