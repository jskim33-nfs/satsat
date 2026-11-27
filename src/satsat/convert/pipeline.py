"""변환 단계: 원본 → PDF → 페이지 이미지 (ARCHITECTURE 5절 3단계).

- 결과는 파일 내용(SHA-256) 기준으로 저장한다. 같은 내용의 사본·이동 파일은 다시 변환하지 않는다.
- 변환기 순서(D-12): 한글/PowerPoint/Excel 자동화 → 실패하면 LibreOffice.
  암호·DRM 문서는 다른 변환기로도 시도하지 않는다.
- 품질 검사: 쪽수 상식 검사(원본 보고 쪽수 대비), 빈 페이지 비율, 텍스트 레이어 유무.
- 변환 PDF·페이지 이미지·썸네일은 암호화 저장소에만 둔다. 평문은 EFS 작업 폴더에서만, 작업 후 삭제.
"""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import sqlcipher3

from satsat.convert.libreoffice import PROFILE_TEMPLATE_NAME, find_soffice, run_libreoffice
from satsat.convert.office import ConvertError, EngineResult, ProtectedDocumentError, run_office
from satsat.convert.render import (
    ImageDecodeError,
    PdfOpenError,
    RenderedPage,
    has_security_handler,
    open_pdf,
    render_image,
    render_pdf,
)
from satsat.ingest.queue import FileJob, PermanentError
from satsat.store.storage import Storage

# 렌더링 방식(해상도·형식)이 바뀌면 올린다 → 기존 결과를 다시 만든다
RENDER_VERSION = 1
MAX_PAGES = 3000
IMAGE_FORMATS = ("jpg", "png")
ENGINE_CHAINS: dict[str, tuple[str, ...]] = {
    "hwp": ("hancom", "libreoffice"),
    "hwpx": ("hancom", "libreoffice"),
    "ppt": ("powerpoint", "libreoffice"),
    "pptx": ("powerpoint", "libreoffice"),
    "xls": ("excel", "libreoffice"),
    "xlsx": ("excel", "libreoffice"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS renditions (
    sha256         TEXT PRIMARY KEY,
    render_version INTEGER NOT NULL,
    engine         TEXT NOT NULL,     -- hancom | powerpoint | excel | libreoffice | pdf | image
    pdf_id         TEXT,              -- 변환 PDF blob (이미지 입력은 NULL)
    sidecar_id     TEXT,              -- 원본 프로그램의 구조 정보 blob (PowerPoint 제목·노트)
    page_count     INTEGER NOT NULL,
    native_pages   INTEGER,           -- 원본 프로그램이 보고한 쪽수
    flags          TEXT NOT NULL DEFAULT '[]',
    info           TEXT NOT NULL DEFAULT '{}',
    seconds        REAL NOT NULL,
    created_at     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    sha256     TEXT NOT NULL REFERENCES renditions(sha256) ON DELETE CASCADE,
    page_no    INTEGER NOT NULL,
    image_id   TEXT NOT NULL,
    thumb_id   TEXT NOT NULL,
    width      INTEGER NOT NULL,
    height     INTEGER NOT NULL,
    blank      INTEGER NOT NULL,
    text_chars INTEGER,
    PRIMARY KEY (sha256, page_no)
);
"""

# 품질 표시 (quality_flags)
FLAG_FALLBACK = "fallback_engine"  # 기본 변환기 실패 → 대체 경로 사용
FLAG_PAGES_UNVERIFIED = "page_count_unverified"  # 원본 쪽수를 몰라 비교 못 함 (D-12)
FLAG_PAGES_MISMATCH = "page_count_mismatch"
FLAG_MANY_BLANK = "many_blank_pages"  # 빈 페이지 절반 이상
FLAG_ALL_BLANK = "all_blank"
FLAG_NO_TEXT = "no_text_layer"  # 글자 레이어 없음 → OCR 대상 (스캔 의심)
FLAG_PDF_SECURITY = "pdf_security_handler"  # 권한 제한 PDF (열람은 됨, 점검 대상)

# 암호화된 OOXML(OLE로 감싸짐)·PowerPoint 97 암호화의 스트림 이름
# (OLE 디렉터리 항목은 128바이트 정렬)
_PROTECTED_STREAM_NAMES = tuple(
    n.encode("utf-16-le") for n in ("EncryptionInfo", "EncryptedSummary")
)


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    conn.executescript(SCHEMA)


def timeout_for(size_bytes: int) -> float:
    return min(120 + size_bytes / 1_000_000 * 15, 900)


def ole_protected(path: Path) -> bool:
    """OLE 컨테이너에 암호화 스트림이 있는지 (읽기 전용, 비밀번호 시도 없음)."""
    chunk, overlap, offset = 1 << 20, 64, 0
    with open(path, "rb") as f:
        tail = b""
        while block := f.read(chunk):
            data = tail + block
            base = offset - len(tail)
            for name in _PROTECTED_STREAM_NAMES:
                pos = data.find(name)
                while pos != -1:
                    if (base + pos) % 128 == 0:
                        return True
                    pos = data.find(name, pos + 1)
            tail = data[-overlap:]
            offset += len(block)
    return False


# ───────── 변환기 묶음 (테스트에서 바꿔 끼움) ─────────

Converter = Callable[[str, Path, Path, Path, float], EngineResult]


@dataclass
class Converters:
    """engine 이름 → 변환 함수(engine, src, out_pdf, workdir, timeout)."""

    storage: Storage
    soffice: Path | None = field(default_factory=find_soffice)

    def __call__(self, engine: str, src: Path, out: Path, workdir: Path, timeout: float):
        if engine == "libreoffice":
            template = self.storage.work_base / PROFILE_TEMPLATE_NAME
            return run_libreoffice(
                src, out, workdir, timeout, soffice=self.soffice, template=template
            )
        return run_office(engine, src, out, workdir, timeout)


# ───────── 품질 검사 ─────────


def check_page_count(pages: int, native: int | None) -> list[str]:
    """쪽수 상식 검사. 결과를 버려야 하면 ConvertError (Q1: 확장 없는 LibreOffice의 쓰레기 PDF)."""
    if pages == 0:
        raise ConvertError("PDF에 페이지 없음")
    if pages > MAX_PAGES:
        raise ConvertError(f"쪽수 상식 밖({pages}쪽)")
    if native is None:
        return [FLAG_PAGES_UNVERIFIED]
    if native > 0 and pages > 2 * native + 10:
        raise ConvertError(f"쪽수 상식 밖(원본 {native}쪽 → {pages}쪽)")
    return [FLAG_PAGES_MISMATCH] if pages != native else []


def page_flags(pages: list[RenderedPage]) -> list[str]:
    flags = []
    blank = sum(p.blank for p in pages)
    if blank == len(pages):
        flags.append(FLAG_ALL_BLANK)
    elif len(pages) >= 2 and blank * 2 >= len(pages):
        flags.append(FLAG_MANY_BLANK)
    inked = [p for p in pages if not p.blank and p.text_chars is not None]
    if inked and all(p.text_chars == 0 for p in inked):
        flags.append(FLAG_NO_TEXT)
    return flags


# ───────── 실행 ─────────


@dataclass(frozen=True)
class ConvertOutcome:
    engine: str
    page_count: int
    flags: tuple[str, ...]
    cached: bool
    seconds: float


def _cached(conn: sqlcipher3.Connection, sha: str) -> ConvertOutcome | None:
    row = conn.execute(
        "SELECT engine, page_count, flags, seconds FROM renditions "
        "WHERE sha256=? AND render_version=?",
        (sha, RENDER_VERSION),
    ).fetchone()
    if row is None:
        return None
    return ConvertOutcome(row[0], row[1], tuple(json.loads(row[2])), True, row[3])


def _office_to_pdf(
    storage: Storage, job: FileJob, converters: Converter
) -> tuple[bytes, str, EngineResult, list[str]]:
    """변환기 순서대로 시도. (PDF, 엔진, 변환기 결과, 표시) 또는 PermanentError."""
    chain = ENGINE_CHAINS[job.format]
    if job.format in ("ppt", "xls") and ole_protected(job.path):
        raise PermanentError("암호가 걸린 문서(암호화 스트림)")
    timeout = timeout_for(job.path.stat().st_size)
    reasons: list[str] = []
    with storage.workdir("convert") as wd:
        src = wd / f"input.{job.format}"
        shutil.copyfile(job.path, src)  # 원본은 읽기만. 변환기가 원본 옆에 파일을 만들지 않게
        for i, engine in enumerate(chain):
            out = wd / f"out-{engine}.pdf"
            try:
                res = converters(engine, src, out, wd, timeout)
                data = out.read_bytes()
                try:
                    pdf = open_pdf(data)
                except PdfOpenError as e:
                    raise ConvertError(f"{engine}: 결과 PDF 열기 실패") from e
                try:
                    flags = check_page_count(len(pdf), res.native_pages)
                finally:
                    pdf.close()
            except ProtectedDocumentError as e:
                raise PermanentError(str(e)) from e
            except ConvertError as e:
                reasons.append(str(e))
                continue
            if i > 0:
                flags.append(FLAG_FALLBACK)
            return data, engine, res, flags
    raise PermanentError("변환 실패: " + " / ".join(reasons))


def convert_job(
    storage: Storage,
    conn: sqlcipher3.Connection,
    job: FileJob,
    converters: Converter | None = None,
) -> ConvertOutcome:
    """파일 하나를 변환해 저장한다. 이미 같은 내용의 결과가 있으면 건너뛴다."""
    ensure_schema(conn)
    if (hit := _cached(conn, job.sha256)) is not None:
        return hit
    t0 = time.perf_counter()
    info: dict = {}
    flags: list[str] = []
    native: int | None = None
    pdf_bytes: bytes | None = None
    sidecar: dict | None = None

    if job.format in IMAGE_FORMATS:
        try:
            pages = [render_image(job.path.read_bytes())]
        except ImageDecodeError as e:
            raise PermanentError(str(e)) from e
        engine = "image"
        native = 1
    else:
        if job.format == "pdf":
            pdf_bytes, engine = job.path.read_bytes(), "pdf"
        elif job.format in ENGINE_CHAINS:
            pdf_bytes, engine, res, flags = _office_to_pdf(
                storage, job, converters or Converters(storage)
            )
            native, info, sidecar = res.native_pages, res.info, res.sidecar
        else:
            raise PermanentError(f"변환 경로 없는 형식: {job.format}")
        try:
            pdf = open_pdf(pdf_bytes)
        except PdfOpenError as e:
            raise PermanentError(str(e)) from e
        try:
            if engine == "pdf":
                try:
                    flags = check_page_count(len(pdf), len(pdf))
                except ConvertError as e:
                    raise PermanentError(str(e)) from e
                native = len(pdf)
            if has_security_handler(pdf):
                flags.append(FLAG_PDF_SECURITY)
            pages = list(render_pdf(pdf))
        finally:
            pdf.close()

    flags += page_flags(pages)
    seconds = round(time.perf_counter() - t0, 2)
    _save(
        storage, conn, job.sha256, engine, pdf_bytes, pages, native, flags, info, seconds, sidecar
    )
    return ConvertOutcome(engine, len(pages), tuple(flags), False, seconds)


def _save(
    storage: Storage,
    conn: sqlcipher3.Connection,
    sha: str,
    engine: str,
    pdf_bytes: bytes | None,
    pages: list[RenderedPage],
    native: int | None,
    flags: list[str],
    info: dict,
    seconds: float,
    sidecar: dict | None,
) -> None:
    blobs = storage.blobs
    pdf_id = blobs.put_named("pdf", sha, pdf_bytes) if pdf_bytes is not None else None
    sidecar_id = (
        blobs.put_named("sidecar", sha, json.dumps(sidecar, ensure_ascii=False).encode("utf-8"))
        if sidecar is not None
        else None
    )
    rows = []
    for p in pages:
        key = f"{sha}:{p.page_no}"
        rows.append((
            sha, p.page_no, blobs.put_named("page", key, p.image),
            blobs.put_named("thumb", key, p.thumb), p.width, p.height, int(p.blank), p.text_chars,
        ))  # fmt: skip
    with conn:  # blob을 다 쓴 뒤 한 트랜잭션으로 기록 → 중간에 죽어도 반쯤 된 결과가 안 남음
        conn.execute("DELETE FROM pages WHERE sha256=?", (sha,))
        conn.execute("DELETE FROM renditions WHERE sha256=?", (sha,))
        conn.execute(
            "INSERT INTO renditions(sha256, render_version, engine, pdf_id, sidecar_id, "
            "page_count, native_pages, flags, info, seconds, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                sha, RENDER_VERSION, engine, pdf_id, sidecar_id, len(pages), native,
                json.dumps(sorted(set(flags))), json.dumps(info), seconds, time.time(),
            ),
        )  # fmt: skip
        conn.executemany("INSERT INTO pages VALUES (?,?,?,?,?,?,?,?)", rows)


def page_mismatch_docs(conn: sqlcipher3.Connection) -> list[str]:
    """원본 프로그램이 알려 준 쪽 수와 변환 PDF 쪽 수가 다른 문서."""
    ensure_schema(conn)
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT r.sha256 FROM renditions r JOIN files f ON f.sha256 = r.sha256 "
        "WHERE f.status='done' AND r.native_pages IS NOT NULL AND r.native_pages != r.page_count"
    )]  # fmt: skip


def invalidate(conn: sqlcipher3.Connection, shas: Sequence[str]) -> int:
    """문서를 처음부터 다시 처리하게 표시: 변환·추출 결과와 쪽 번호에 매인 판독(OCR·그림 설명)을
    지우고 파일을 대기(pending)로. 다음 index/update가 변환부터 다시 한다. 표시한 파일 수."""
    ensure_schema(conn)
    n = 0
    with conn:
        for sha in shas:
            conn.execute("DELETE FROM renditions WHERE sha256=?", (sha,))
            for table in ("extractions", "page_ocr", "page_figs", "fig_scans"):
                if conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone():
                    conn.execute(f"DELETE FROM {table} WHERE sha256=?", (sha,))
            n += conn.execute(
                "UPDATE files SET status='pending', attempts=0, error=NULL, updated_at=? "
                "WHERE sha256=? AND status='done'",
                (time.time(), sha),
            ).rowcount
    return n


def make_handler(
    storage: Storage, conn: sqlcipher3.Connection, converters: Converter | None = None
) -> Callable[[FileJob], None]:
    """ingest.process_pending에 넘길 핸들러."""

    def handle(job: FileJob) -> None:
        convert_job(storage, conn, job, converters)

    return handle


# ───────── 관리 화면용 목록 ─────────


@dataclass(frozen=True)
class FailureRow:
    file_id: int
    rel_path: str
    format: str | None
    error: str | None
    flags: tuple[str, ...]


@dataclass(frozen=True)
class QualityRow:
    file_id: int
    rel_path: str
    format: str
    engine: str
    page_count: int
    native_pages: int | None
    flags: tuple[str, ...]


def list_failures(conn: sqlcipher3.Connection) -> list[FailureRow]:
    return [
        FailureRow(r[0], r[1], r[2], r[3], tuple(json.loads(r[4])))
        for r in conn.execute(
            "SELECT id, rel_path, format, error, flags FROM files WHERE status='failed' ORDER BY id"
        )
    ]


def list_quality_issues(conn: sqlcipher3.Connection) -> list[QualityRow]:
    ensure_schema(conn)
    return [
        QualityRow(r[0], r[1], r[2], r[3], r[4], r[5], tuple(json.loads(r[6])))
        for r in conn.execute(
            "SELECT f.id, f.rel_path, f.format, r.engine, r.page_count, r.native_pages, r.flags "
            "FROM files f JOIN renditions r ON r.sha256 = f.sha256 "
            "WHERE f.status='done' AND r.flags != '[]' ORDER BY f.id"
        )
    ]
