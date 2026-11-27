"""OCR 단계 (D-20): 글자 레이어가 없는 쪽을 VLM으로 판독하고 Windows OCR로 교차 확인한다.

- 대상: 살아 있는 문서 중 `page_texts.needs_ocr=1`인 쪽. 쪽마다 바로 저장 → 중단해도 이어서 한다.
- 주 엔진(VLM) 결과만 검색 청크(`chunk_type='ocr'`)가 된다. 교차 확인 결과는 저장만 한다
  (Windows OCR은 잘못 읽은 글자가 많아 색인하면 잡음이 늘어난다).
- 일치도 = 두 결과의 순서 무시 글자 F1 (둘 다 비면 1). 기준 미만이면 `ocr_low_agreement` 표시.
  일치도는 "판독하기 어려운 쪽"을 가려내는 지표일 뿐, VLM 결과가 맞다는 보증이 아니다.
- 이미지는 메모리에서 만든다. Windows OCR이 읽을 PNG는 암호화 작업 폴더에서 바로 지운다.
- OCR 결과는 원문이 아니라 AI 판독이다 → 화면에서 'OCR(AI 판독)'으로 구분해 표시한다.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import pypdfium2 as pdfium
import sqlcipher3

from satsat.extract.ocr import (
    OCR_RENDER_DPI,
    OcrEngine,
    OcrError,
    OcrPage,
    _png,
    char_bag_f1,
    normalize_for_cer,
)
from satsat.extract.pipeline import ensure_schema as extract_schema
from satsat.extract.structure import TARGET_CHARS, _split_long
from satsat.extract.textfix import latex_to_text
from satsat.models.base import ModelError
from satsat.store.storage import Storage

OCRJOB_VERSION = 1
CHUNK_TYPE = "ocr"
LOW_AGREEMENT = 0.5
# 둘 중 긴 결과가 이보다 짧으면 일치도를 따지지 않는다. 사진 속 짧은 표기는 F1이 크게 흔들려
# (실측: 50자 미만 708쪽 중 56%가 0.5 미만) 확인 목록이 쓸모없어진다.
MIN_CHARS_FOR_AGREEMENT = 50
OCR_MAX_EDGE = 3000  # 대형 도면은 이 이상 키우지 않는다 (VLM 입력·메모리)
MAX_CONSECUTIVE_FAILURES = 3
MAX_REPEAT_LINES = 2  # 같은 줄이 연달아 이보다 많이 나오면 VLM 반복으로 보고 자른다

FLAG_LOW_AGREEMENT = "ocr_low_agreement"
FLAG_CHECK_FAILED = "ocr_check_failed"
FLAG_REPEAT_TRIMMED = "ocr_repeat_trimmed"

SCHEMA = """
CREATE TABLE IF NOT EXISTS page_ocr (
    sha256         TEXT NOT NULL,
    page_no        INTEGER NOT NULL,
    job_version    INTEGER NOT NULL,
    engine         TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    text           TEXT NOT NULL,     -- 주 엔진 판독 결과 (검색 청크의 원천)
    confidence     REAL,              -- 엔진 자체 신뢰도 (없으면 NULL)
    check_engine   TEXT,
    check_text     TEXT,              -- 교차 확인 결과 (색인하지 않음)
    agreement      REAL,              -- 두 결과 일치도 0~1, 교차 확인 실패 시 NULL
    flags          TEXT NOT NULL DEFAULT '[]',
    created_at     REAL NOT NULL,
    PRIMARY KEY (sha256, page_no)
);
"""

_LIVE_SHAS = "SELECT DISTINCT sha256 FROM files WHERE status='done'"


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    extract_schema(conn)
    conn.executescript(SCHEMA)


@dataclass
class OcrReport:
    done: int = 0
    failed: int = 0
    low_agreement: int = 0
    docs: set[str] = field(default_factory=set)


# ───────── 결과 정리 ─────────

_MD_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def clean_vlm_text(text: str) -> tuple[str, bool]:
    """VLM 출력에서 마크다운 장식·코드 울타리·반복 줄을 걷어 낸다. (정리된 글, 반복을 잘랐는지)"""
    out: list[str] = []
    trimmed = False
    run = 0
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("```") or _MD_RULE.match(line):
            continue
        line = re.sub(r"^#{1,6}\s+", "", line).replace("**", "")
        if line.startswith("|") and line.endswith("|"):
            line = " ".join(c.strip() for c in line.strip("|").split("|") if c.strip())
        if not line:
            continue
        if out and line == out[-1]:
            run += 1
            if run >= MAX_REPEAT_LINES:
                trimmed = True
                continue
        else:
            run = 0
        out.append(line)
    # 수식 표기($\times$ 등)는 일반 글자로 — 원문의 ×·μ·°와 검색이 맞게 (textfix)
    return latex_to_text("\n".join(out)), trimmed


def agreement(a: str, b: str) -> float:
    if not a.strip() and not b.strip():
        return 1.0
    return char_bag_f1(a, b)


def split_ocr_text(text: str) -> list[str]:
    """판독 결과 → 청크 본문들 (줄을 이어 붙이다 TARGET_CHARS에서 끊는다)."""
    parts: list[str] = []
    buf: list[str] = []
    size = 0
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        buf.append(line)
        size += len(line) + 1
        if size >= TARGET_CHARS:
            parts.extend(_split_long(" ".join(buf)))
            buf, size = [], 0
    if buf:
        parts.extend(_split_long(" ".join(buf)))
    return parts


# ───────── 대상·이미지 ─────────


def pending_pages(conn: sqlcipher3.Connection, sha: str | None = None) -> list[tuple[str, int]]:
    ensure_schema(conn)
    sql = (
        "SELECT p.sha256, p.page_no FROM page_texts p "
        "LEFT JOIN page_ocr o ON o.sha256 = p.sha256 AND o.page_no = p.page_no "
        f"WHERE p.needs_ocr = 1 AND o.sha256 IS NULL AND p.sha256 IN ({_LIVE_SHAS})"
    )
    params: tuple = ()
    if sha is not None:
        sql += " AND p.sha256 = ?"
        params = (sha,)
    return [(r[0], r[1]) for r in conn.execute(sql + " ORDER BY p.sha256, p.page_no", params)]


def page_png(storage: Storage, conn: sqlcipher3.Connection, sha: str, page_no: int) -> bytes:
    """OCR용 PNG (메모리). 변환 PDF는 200 DPI로 새로 렌더링, 이미지 입력은 저장된 쪽 이미지."""
    row = conn.execute("SELECT pdf_id FROM renditions WHERE sha256=?", (sha,)).fetchone()
    if row and row[0]:
        pdf = pdfium.PdfDocument(storage.blobs.get(row[0]))
        try:
            page = pdf[page_no - 1]
            w, h = page.get_size()
            scale = min(OCR_RENDER_DPI / 72, OCR_MAX_EDGE / max(w, h, 1))
            img = page.render(scale=scale, fill_color=(255, 255, 255, 255)).to_pil()
            page.close()
        finally:
            pdf.close()
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        return buf.getvalue()
    img_row = conn.execute(
        "SELECT image_id FROM pages WHERE sha256=? AND page_no=?", (sha, page_no)
    ).fetchone()
    if img_row is None:
        raise OcrError("쪽 이미지 없음")
    return _png(storage.blobs.get(img_row[0]))


# ───────── 실행 ─────────


def _check(engine: OcrEngine | None, images: list[bytes]) -> list[OcrPage | None]:
    """교차 확인. 일시 실패가 있어(실측 1,084쪽 중 52쪽, 다시 하면 정상) 한 번 더 시도한다."""
    if engine is None:
        return [None] * len(images)
    for _ in range(2):
        try:
            return list(engine.recognize(images))
        except (OcrError, OSError, ValueError, subprocess.TimeoutExpired):
            continue
    return [None] * len(images)


def judge(
    text: str, check_text: str | None, *, checked: bool, trimmed: bool
) -> tuple[float | None, list[str]]:
    """(일치도, 표시). checked=교차 확인을 시도했는지."""
    flags = [FLAG_REPEAT_TRIMMED] if trimmed else []
    if check_text is None:
        if checked:
            flags.append(FLAG_CHECK_FAILED)
        return None, flags
    agree = agreement(text, check_text)
    longer = max(len(normalize_for_cer(text)), len(normalize_for_cer(check_text)))
    if agree < LOW_AGREEMENT and longer >= MIN_CHARS_FOR_AGREEMENT:
        flags.append(FLAG_LOW_AGREEMENT)
    return agree, flags


def refresh_checks(
    storage: Storage,
    conn: sqlcipher3.Connection,
    check: OcrEngine | None,
    *,
    batch: int = 8,
) -> int:
    """저장된 판독의 표시를 현재 기준으로 다시 매기고, 교차 확인이 실패했던 쪽은 다시 확인한다.

    주 엔진(느림)은 다시 돌리지 않는다. 바뀐 행 수.
    """
    ensure_schema(conn)
    rows = conn.execute(
        "SELECT sha256, page_no, text, check_engine, check_text, agreement, flags FROM page_ocr"
    ).fetchall()
    retry = [r for r in rows if check is not None and r[4] is None]
    fresh: dict[tuple[str, int], str] = {}
    for i in range(0, len(retry), batch):
        part = retry[i : i + batch]
        images = [page_png(storage, conn, r[0], r[1]) for r in part]
        for r, res in zip(part, _check(check, images), strict=True):
            if res is not None:
                fresh[(r[0], r[1])] = res.text
    changed = 0
    with conn:
        for sha, no, text, check_engine, check_text, old_agree, old_flags in rows:
            new_check = fresh.get((sha, no), check_text)
            checked = check_engine is not None or (sha, no) in fresh
            trimmed = FLAG_REPEAT_TRIMMED in json.loads(old_flags)
            agree, flags = judge(text, new_check, checked=checked, trimmed=trimmed)
            if (new_check, agree, json.dumps(flags)) == (check_text, old_agree, old_flags):
                continue
            conn.execute(
                "UPDATE page_ocr SET check_engine=?, check_text=?, agreement=?, flags=? "
                "WHERE sha256=? AND page_no=?",
                (check.name if (sha, no) in fresh and check else check_engine, new_check, agree,
                 json.dumps(flags), sha, no),
            )  # fmt: skip
            changed += 1
    return changed


def ocr_pages(
    storage: Storage,
    conn: sqlcipher3.Connection,
    primary: OcrEngine,
    primary_version: str,
    check: OcrEngine | None = None,
    *,
    sha: str | None = None,
    limit: int | None = None,
    batch: int = 8,
    after_doc: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    on_page: Callable[[int, int], None] | None = None,
) -> OcrReport:
    """판독하지 않은 쪽을 처리한다. 문서마다 끝나면 OCR 청크를 반영하고 after_doc를 부른다."""
    todo = pending_pages(conn, sha)
    if limit is not None:
        todo = todo[:limit]
    by_doc: dict[str, list[int]] = {}
    for s, no in todo:
        by_doc.setdefault(s, []).append(no)

    report = OcrReport()
    consecutive = 0
    total = len(todo)
    for s, nos in by_doc.items():
        saved = 0
        for i in range(0, len(nos), batch):
            if should_stop():
                break
            part = nos[i : i + batch]
            images = [page_png(storage, conn, s, no) for no in part]
            checks = _check(check, images)
            for no, img, chk in zip(part, images, checks, strict=True):
                if should_stop():
                    break
                try:
                    (res,) = primary.recognize([img])
                except (ModelError, OcrError) as e:
                    report.failed += 1
                    consecutive += 1
                    if consecutive >= MAX_CONSECUTIVE_FAILURES:
                        if saved:
                            _finish_doc(conn, s, after_doc)
                        raise OcrError(
                            "주 OCR 엔진이 연속으로 실패했습니다 (모델 서버 확인)."
                        ) from e
                    continue
                consecutive = 0
                text, trimmed = clean_vlm_text(res.text)
                agree, flags = judge(
                    text, chk.text if chk else None, checked=check is not None, trimmed=trimmed
                )
                report.low_agreement += FLAG_LOW_AGREEMENT in flags
                with conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO page_ocr(sha256, page_no, job_version, engine, "
                        "engine_version, text, confidence, check_engine, check_text, agreement, "
                        "flags, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (s, no, OCRJOB_VERSION, primary.name, primary_version, text, res.confidence,
                         check.name if check else None, chk.text if chk else None, agree,
                         json.dumps(flags), time.time()),
                    )  # fmt: skip
                saved += 1
                report.done += 1
                if on_page:
                    on_page(report.done + report.failed, total)
            else:
                continue
            break  # 안쪽에서 중지
        if saved:
            _finish_doc(conn, s, after_doc)
            report.docs.add(s)
        if should_stop():
            break
    return report


def _finish_doc(
    conn: sqlcipher3.Connection, sha: str, after_doc: Callable[[str], None] | None
) -> None:
    apply_ocr(conn, sha)
    if after_doc:
        after_doc(sha)


def apply_ocr(conn: sqlcipher3.Connection, sha: str) -> int:
    """판독 결과를 OCR 청크로 반영한다 (기존 OCR 청크는 교체). 재추출 뒤에도 불러 복원한다.

    제목 경로는 그 쪽 또는 앞쪽의 마지막 원문 청크를 따른다 (슬라이드 제목 등).
    """
    ensure_schema(conn)
    rows = conn.execute(
        "SELECT o.page_no, o.text FROM page_ocr o JOIN page_texts p "
        "ON p.sha256 = o.sha256 AND p.page_no = o.page_no "
        "WHERE o.sha256 = ? AND p.needs_ocr = 1 ORDER BY o.page_no",
        (sha,),
    ).fetchall()
    n = 0
    with conn:
        conn.execute("DELETE FROM chunks WHERE sha256=? AND chunk_type=?", (sha, CHUNK_TYPE))
        seq = conn.execute(
            "SELECT COALESCE(MAX(seq), -1) + 1 FROM chunks WHERE sha256=?", (sha,)
        ).fetchone()[0]
        for page_no, text in rows:
            head = conn.execute(
                "SELECT heading_path FROM chunks WHERE sha256=? AND page_no<=? AND chunk_type!=? "
                "ORDER BY page_no DESC, seq DESC LIMIT 1",
                (sha, page_no, CHUNK_TYPE),
            ).fetchone()
            for part in split_ocr_text(text):
                conn.execute(
                    "INSERT INTO chunks(sha256, page_no, seq, heading_path, text, chunk_type) "
                    "VALUES (?,?,?,?,?,?)",
                    (sha, page_no, seq, head[0] if head else "", part, CHUNK_TYPE),
                )
                seq += 1
                n += 1
    return n


def page_ocr_info(conn: sqlcipher3.Connection, sha: str, page_no: int) -> dict | None:
    """원본 확인 화면용 판독 결과 (대상이 아니거나 아직이면 None). 표는 미리 만들어 둘 것."""
    row = conn.execute(
        "SELECT o.text, o.engine, o.agreement, o.flags FROM page_ocr o JOIN page_texts p "
        "ON p.sha256 = o.sha256 AND p.page_no = o.page_no "
        "WHERE o.sha256=? AND o.page_no=? AND p.needs_ocr=1",
        (sha, page_no),
    ).fetchone()
    if row is None:
        return None
    flags = json.loads(row[3])
    return {
        "text": row[0],
        "engine": row[1],
        "agreement": row[2],
        "low_agreement": FLAG_LOW_AGREEMENT in flags,
    }


def renormalize(conn: sqlcipher3.Connection) -> list[str]:
    """이미 저장된 판독 글의 수식 표기를 일반 글자로 (다시 판독하지 않음). 바뀐 문서 ID 목록.
    바뀐 문서는 OCR 청크도 다시 만든다 — 호출한 쪽이 토큰·임베딩을 갱신할 것."""
    ensure_schema(conn)
    changed: set[str] = set()
    for sha, page_no, text in conn.execute("SELECT sha256, page_no, text FROM page_ocr").fetchall():
        new = latex_to_text(text or "")
        if new != (text or ""):
            with conn:
                conn.execute(
                    "UPDATE page_ocr SET text=? WHERE sha256=? AND page_no=?", (new, sha, page_no)
                )
            changed.add(sha)
    for sha in changed:
        apply_ocr(conn, sha)
    return sorted(changed)


def low_agreement_pages(
    conn: sqlcipher3.Connection, limit: int = 200
) -> list[tuple[str, int, float]]:
    """교차 확인 일치도가 낮은 쪽 [(문서 ID, 쪽, 일치도)] — 관리 화면 점검 목록 (낮은 순)."""
    ensure_schema(conn)
    return conn.execute(
        "SELECT o.sha256, o.page_no, o.agreement FROM page_ocr o JOIN page_texts p "
        "ON p.sha256=o.sha256 AND p.page_no=o.page_no "
        f"WHERE p.needs_ocr=1 AND o.flags LIKE ? AND o.sha256 IN ({_LIVE_SHAS}) "
        "ORDER BY o.agreement, o.sha256, o.page_no LIMIT ?",
        (f"%{FLAG_LOW_AGREEMENT}%", limit),
    ).fetchall()


def ocr_summary(conn: sqlcipher3.Connection) -> dict[str, int]:
    ensure_schema(conn)
    live = f"p.sha256 IN ({_LIVE_SHAS})"
    target = conn.execute(
        f"SELECT COUNT(*) FROM page_texts p WHERE p.needs_ocr=1 AND {live}"
    ).fetchone()[0]
    done, low = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(o.flags LIKE ?), 0) FROM page_ocr o JOIN page_texts p "
        f"ON p.sha256=o.sha256 AND p.page_no=o.page_no WHERE p.needs_ocr=1 AND {live}",
        (f"%{FLAG_LOW_AGREEMENT}%",),
    ).fetchone()
    return {"target": target, "done": done, "low_agreement": low}
