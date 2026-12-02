"""추출 단계: 변환 결과 → 페이지 원문·청크 (ARCHITECTURE 5절 4단계).

- 입력은 convert가 남긴 암호화 PDF·구조 정보(PowerPoint 제목·노트). 복호화는 메모리에서만.
- 결과는 파일 내용(SHA-256) 기준. 원문·청크는 SQLCipher DB에만 저장한다.
- 글자 레이어가 없거나 깨진 페이지는 `needs_ocr`로 표시한다 (OCR은 별도 단계).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

import sqlcipher3

from satsat.convert.pipeline import ensure_schema as convert_schema
from satsat.convert.render import PdfOpenError, open_pdf
from satsat.extract.pdftext import PageLines, read_pages, read_toc
from satsat.extract.structure import build_chunks
from satsat.store.storage import Storage

# 2: 숫자뿐인 줄을 머리말로 지우지 않음 (표 숫자 행 보존) · 3: 엑셀 표 요약 조각
# 4: PDF 글자의 비문자 U+FFFE·U+FFFF 버림 (낱말에 붙어 키워드 검색이 안 되던 것)
# 5: 짧은 제목 줄(표 칸)만으로 조각을 끊지 않음 · 열이 넘어간 엑셀 행은 값이 있는 쪽으로
EXTRACT_VERSION = 5
MIN_TEXT_CHARS = 10  # 이보다 적으면 글자 레이어 없음으로 본다
GARBLED_RATIO = 0.1

FLAG_TEXT_GARBLED = "text_garbled"  # 글꼴 인코딩 깨짐 의심 → OCR 대상
FLAG_NEEDS_OCR = "needs_ocr"  # 글자 레이어 없는 페이지가 있음
FLAG_HEADINGS_FROM_TOC = "headings_toc"
FLAG_NOTES = "speaker_notes"

SCHEMA = """
CREATE TABLE IF NOT EXISTS extractions (
    sha256          TEXT PRIMARY KEY,
    extract_version INTEGER NOT NULL,
    chunk_count     INTEGER NOT NULL,
    flags           TEXT NOT NULL DEFAULT '[]',
    created_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS page_texts (
    sha256    TEXT NOT NULL,
    page_no   INTEGER NOT NULL,
    text      TEXT NOT NULL,      -- 페이지 원문 (머리말·꼬리말 포함)
    notes     TEXT,               -- 발표자 노트
    chars     INTEGER NOT NULL,
    source    TEXT NOT NULL,      -- pdf | none (이후 ocr)
    needs_ocr INTEGER NOT NULL,
    flags     TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (sha256, page_no)
);
CREATE TABLE IF NOT EXISTS chunks (
    id           INTEGER PRIMARY KEY,
    sha256       TEXT NOT NULL,
    page_no      INTEGER NOT NULL,
    seq          INTEGER NOT NULL,
    heading_path TEXT NOT NULL,
    text         TEXT NOT NULL,
    chunk_type   TEXT NOT NULL,   -- body | caption | notes | ocr (이후 table, sheet_row)
    UNIQUE (sha256, seq)
);
CREATE INDEX IF NOT EXISTS chunks_sha_page ON chunks(sha256, page_no);
"""


class ExtractError(RuntimeError):
    """변환 결과가 없거나 읽을 수 없음."""


@dataclass(frozen=True)
class ExtractOutcome:
    pages: int
    chunks: int
    ocr_pages: int
    flags: tuple[str, ...]
    cached: bool


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    convert_schema(conn)  # renditions·pages를 읽는다
    conn.executescript(SCHEMA)


def _page_needs_ocr(p: PageLines, blank: bool) -> tuple[bool, list[str]]:
    if blank:
        return False, []
    if p.chars < MIN_TEXT_CHARS:
        return True, []
    if p.garbled / max(p.chars, 1) > GARBLED_RATIO:
        return True, [FLAG_TEXT_GARBLED]
    return False, []


def extract_job(storage: Storage, conn: sqlcipher3.Connection, sha: str) -> ExtractOutcome:
    ensure_schema(conn)
    row = conn.execute(
        "SELECT extract_version, chunk_count, flags FROM extractions WHERE sha256=?", (sha,)
    ).fetchone()
    if row and row[0] == EXTRACT_VERSION:
        ocr = conn.execute(
            "SELECT COUNT(*) FROM page_texts WHERE sha256=? AND needs_ocr=1", (sha,)
        ).fetchone()[0]
        pages = conn.execute("SELECT COUNT(*) FROM page_texts WHERE sha256=?", (sha,)).fetchone()
        return ExtractOutcome(pages[0], row[1], ocr, tuple(json.loads(row[2])), True)

    rend = conn.execute(
        "SELECT pdf_id, sidecar_id, page_count FROM renditions WHERE sha256=?", (sha,)
    ).fetchone()
    if rend is None:
        raise ExtractError("변환 결과 없음")
    pdf_id, sidecar_id, page_count = rend
    blanks = dict(conn.execute("SELECT page_no, blank FROM pages WHERE sha256=?", (sha,)))

    toc = []
    if pdf_id is None:  # 이미지: 글자 레이어 없음
        pages = [PageLines(n, (), 0, 0) for n in range(1, page_count + 1)]
    else:
        try:
            pdf = open_pdf(storage.blobs.get(pdf_id))
        except PdfOpenError as e:
            raise ExtractError("변환 PDF 열기 실패") from e
        try:
            pages = read_pages(pdf)
            toc = read_toc(pdf)
        finally:
            pdf.close()

    notes: dict[int, str] = {}
    sheets: list[dict] = []
    if sidecar_id is not None:
        side = json.loads(storage.blobs.get(sidecar_id).decode("utf-8"))
        notes = {i + 1: s.get("notes", "") for i, s in enumerate(side.get("slides", []))}
        sheets = side.get("sheets") or []

    chunks = build_chunks(pages, toc, notes)
    if sheets:  # 엑셀: 쪽 단위 청크에 더해 표 요약 + 행 단위 청크 (머리글: 값)
        from pathlib import PurePath

        from satsat.extract.sheets import sheet_chunks

        rel = conn.execute("SELECT MIN(rel_path) FROM files WHERE sha256=?", (sha,)).fetchone()[0]
        title = PurePath(rel.replace("\\", "/")).stem if rel else ""
        texts = {p.page_no: "\n".join(ln.text for ln in p.lines) for p in pages}
        chunks += sheet_chunks(sheets, start_seq=len(chunks), title=title, page_texts=texts)
    flags: set[str] = set()
    if toc:
        flags.add(FLAG_HEADINGS_FROM_TOC)
    if any(notes.values()):
        flags.add(FLAG_NOTES)
    page_rows = []
    ocr_pages = 0
    for p in pages:
        needs, pflags = _page_needs_ocr(p, bool(blanks.get(p.page_no, 0)))
        ocr_pages += needs
        flags.update(pflags)
        page_rows.append((
            sha, p.page_no, "\n".join(ln.text for ln in p.lines), notes.get(p.page_no) or None,
            p.chars, "pdf" if pdf_id else "none", int(needs), json.dumps(pflags),
        ))  # fmt: skip
    if ocr_pages:
        flags.add(FLAG_NEEDS_OCR)

    with conn:
        conn.execute("DELETE FROM chunks WHERE sha256=?", (sha,))
        conn.execute("DELETE FROM page_texts WHERE sha256=?", (sha,))
        conn.execute("DELETE FROM extractions WHERE sha256=?", (sha,))
        conn.executemany("INSERT INTO page_texts VALUES (?,?,?,?,?,?,?,?)", page_rows)
        conn.executemany(
            "INSERT INTO chunks(sha256, page_no, seq, heading_path, text, chunk_type) "
            "VALUES (?,?,?,?,?,?)",
            [(sha, c.page_no, c.seq, c.heading_path, c.text, c.chunk_type) for c in chunks],
        )
        conn.execute(
            "INSERT INTO extractions VALUES (?,?,?,?,?)",
            (sha, EXTRACT_VERSION, len(chunks), json.dumps(sorted(flags)), time.time()),
        )
    if ocr_pages:
        from satsat.extract.ocrjob import apply_ocr  # 순환 import 방지

        apply_ocr(conn, sha)  # 재추출해도 이미 한 OCR 판독 결과는 청크로 되살린다
    from satsat.extract.figures import apply_figs  # 순환 import 방지

    apply_figs(conn, sha)  # 그림 설명도 마찬가지
    return ExtractOutcome(len(pages), len(chunks), ocr_pages, tuple(sorted(flags)), False)
