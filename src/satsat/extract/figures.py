"""그림·도표 설명 (PRD 시나리오 2·3): 쪽 안의 사진·그래프·도면이 "무엇을 보여 주는지" 짧은 설명.

- 대상 쪽: 변환 PDF에서 그림 개체가 쪽 면적의 FIG_MIN_AREA 이상인 쪽. 한 그림이 쪽의 BG_MAX_AREA를
  넘으면 배경(슬라이드 장식·스캔 전체)으로 보고 세지 않는다. 이미지 파일은 쪽 전체가 대상.
- 유사 중복 묶음은 대표 문서 하나만 (같은 그림을 여러 번 설명하지 않게).
- 설명은 로컬 VLM(models 어댑터)이 쪽 이미지를 보고 쓴다.
  원문이 아니므로 화면에서 "그림 설명(AI)"으로 구분.
- 결과는 쪽 단위로 암호화 DB에 저장(이어서 하기), 검색 청크(chunk_type 'figure')로 반영.
- 로그·출력에는 문서 ID·쪽 번호·숫자만.
"""

from __future__ import annotations

import io
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import sqlcipher3
from PIL import Image

from satsat.extract.textfix import latex_to_text
from satsat.models.base import ChatModel, ModelError
from satsat.store.storage import Storage

FIGJOB_VERSION = 1
CHUNK_TYPE = "figure"
FIG_MIN_AREA = 0.08  # 쪽에서 그림이 차지하는 비율 합이 이 이상이면 대상
IMG_MIN_AREA = 0.03  # 이보다 작은 그림(아이콘·로고)은 세지 않음
BG_MAX_AREA = 0.85  # 이보다 큰 그림 하나는 배경으로 봄
RENDER_MAX_EDGE = 1600
MAX_CONSECUTIVE_FAILURES = 3
NONE_MARK = "없음"

PROMPT = (
    "이 이미지는 문서의 한 쪽입니다. 쪽 안에 있는 그림·사진·그래프·도표·도면이 무엇을 보여 주는지 "
    "한국어로 설명하세요.\n"
    "- 그림마다 1~2문장: 종류(현장 사진, 현미경 사진, 그래프, 도면, 구조도, 표 캡처 등)와 내용"
    "(무엇을 찍었는지, 그래프면 축·단위·추세, 화살표·표시가 가리키는 부분).\n"
    "- 쪽의 일반 본문 글자는 옮겨 적지 마세요. 그림 안의 짧은 표시(라벨·범례)는 써도 됩니다.\n"
    "- 보이지 않는 것을 추측하지 마세요.\n"
    "- 수식 기호($…$, \\rightarrow 같은 LaTeX)나 마크다운 없이 일반 글자로 쓰세요"
    " (예: →, °C, μm).\n"
    f"- 설명할 그림이 없으면 '{NONE_MARK}'만 쓰세요."
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS page_figs (
    sha256      TEXT NOT NULL,
    page_no     INTEGER NOT NULL,
    job_version INTEGER NOT NULL,
    model       TEXT NOT NULL,
    text        TEXT NOT NULL,      -- 빈 문자열이면 설명할 그림 없음
    created_at  REAL NOT NULL,
    PRIMARY KEY (sha256, page_no)
);
CREATE TABLE IF NOT EXISTS fig_scans (   -- 문서별 그림 있는 쪽 (한 번 계산하면 다시 안 함)
    sha256      TEXT PRIMARY KEY,
    job_version INTEGER NOT NULL,
    pages       TEXT NOT NULL            -- JSON 쪽 번호 목록
);
"""


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    conn.executescript(SCHEMA)


def figure_pages(pdf: pdfium.PdfDocument) -> list[int]:
    """그림이 있는 쪽 번호 (1부터)."""
    out = []
    for i in range(len(pdf)):
        page = pdf[i]
        w, h = page.get_size()
        total = 0.0
        for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3):
            left, bottom, right, top = obj.get_bounds()
            ratio = max(0.0, right - left) * max(0.0, top - bottom) / max(w * h, 1.0)
            if IMG_MIN_AREA <= ratio <= BG_MAX_AREA:
                total += ratio
        page.close()
        if total >= FIG_MIN_AREA:
            out.append(i + 1)
    return out


def _png(img: Image.Image) -> bytes:
    img.thumbnail((RENDER_MAX_EDGE, RENDER_MAX_EDGE))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


@dataclass
class FigReport:
    done: int = 0
    described: int = 0  # 설명이 나온 쪽 (나머지는 '없음')
    failed: int = 0
    docs: set[str] = field(default_factory=set)


def _targets(
    storage: Storage, conn: sqlcipher3.Connection, group_of: Mapping[str, str], sha: str | None
) -> list[tuple[str, list[int]]]:
    done = {(s, p) for s, p in conn.execute("SELECT sha256, page_no FROM page_figs")}
    scanned = {
        s: json.loads(p)
        for s, p in conn.execute(
            "SELECT sha256, pages FROM fig_scans WHERE job_version=?", (FIGJOB_VERSION,)
        )
    }
    rows = conn.execute(
        "SELECT r.sha256, r.pdf_id, r.page_count FROM renditions r WHERE r.sha256 IN "
        "(SELECT sha256 FROM files WHERE status='done') ORDER BY r.sha256"
    ).fetchall()
    out = []
    for s, pdf_id, count in rows:
        if (sha and s != sha) or group_of.get(s, s) != s:  # 묶음은 대표만
            continue
        if s in scanned:  # 그림 면적 계산은 문서마다 한 번 (내용 해시가 같으면 결과도 같다)
            pages = scanned[s]
        elif pdf_id is None:
            pages = list(range(1, (count or 0) + 1))  # 이미지 파일
        else:
            pdf = pdfium.PdfDocument(storage.blobs.get(pdf_id))
            try:
                pages = figure_pages(pdf)
            finally:
                pdf.close()
        if s not in scanned:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO fig_scans(sha256, job_version, pages) VALUES (?,?,?)",
                    (s, FIGJOB_VERSION, json.dumps(pages)),
                )
        todo = [p for p in pages if (s, p) not in done]
        if todo:
            out.append((s, todo))
    return out


def _render(storage: Storage, conn: sqlcipher3.Connection, sha: str, page_no: int) -> bytes:
    row = conn.execute("SELECT pdf_id FROM renditions WHERE sha256=?", (sha,)).fetchone()
    if row and row[0]:
        pdf = pdfium.PdfDocument(storage.blobs.get(row[0]))
        try:
            page = pdf[page_no - 1]
            w, h = page.get_size()
            img = page.render(scale=min(3.0, RENDER_MAX_EDGE / max(w, h, 1))).to_pil()
            page.close()
        finally:
            pdf.close()
        return _png(img)
    img_id = conn.execute(
        "SELECT image_id FROM pages WHERE sha256=? AND page_no=?", (sha, page_no)
    ).fetchone()[0]
    return _png(Image.open(io.BytesIO(storage.blobs.get(img_id))))


def clean(text: str) -> str:
    t = text.strip().strip("`").strip()
    if not t or t.rstrip(".").strip() == NONE_MARK:
        return ""
    return latex_to_text(t)  # $\rightarrow$ → →, \mu → μ (화면에 ₩rightarrow로 보이던 것)


def renormalize(conn: sqlcipher3.Connection) -> list[str]:
    """이미 저장된 설명에 clean()을 다시 적용 (모델은 다시 부르지 않음). 바뀐 문서 ID 목록.
    바뀐 문서는 'figure' 청크도 다시 만든다 — 호출한 쪽이 토큰·임베딩을 갱신할 것."""
    ensure_schema(conn)
    changed: set[str] = set()
    rows = conn.execute("SELECT sha256, page_no, text FROM page_figs WHERE text != ''").fetchall()
    for sha, page_no, text in rows:
        new = clean(text)
        if new != text:
            with conn:
                conn.execute(
                    "UPDATE page_figs SET text=? WHERE sha256=? AND page_no=?", (new, sha, page_no)
                )
            changed.add(sha)
    for sha in changed:
        apply_figs(conn, sha)
    return sorted(changed)


def describe_pages(
    storage: Storage,
    conn: sqlcipher3.Connection,
    chat: ChatModel,
    *,
    group_of: Mapping[str, str] | None = None,
    sha: str | None = None,
    limit: int | None = None,
    after_doc: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    on_page: Callable[[int, int], None] | None = None,
) -> FigReport:
    if chat.is_external:
        raise ModelError("외부 모델로 쪽 이미지를 보내지 않습니다.")
    ensure_schema(conn)
    targets = _targets(storage, conn, group_of or {}, sha)
    total = sum(len(p) for _, p in targets)
    if limit is not None:
        total = min(total, limit)
    rep = FigReport()
    fails = 0
    for doc, pages in targets:
        for page_no in pages:
            if should_stop() or (limit is not None and rep.done >= limit):
                break
            try:
                out = chat.generate(
                    [{"role": "user", "content": PROMPT}],
                    images=[_render(storage, conn, doc, page_no)],
                )
            except ModelError:
                rep.failed += 1
                fails += 1
                if fails >= MAX_CONSECUTIVE_FAILURES:
                    raise
                continue
            fails = 0
            text = clean(out.text)
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO page_figs(sha256, page_no, job_version, model, text, "
                    "created_at) VALUES (?,?,?,?,?,?)",
                    (doc, page_no, FIGJOB_VERSION, chat.model_id, text, time.time()),
                )
            rep.done += 1
            rep.described += bool(text)
            rep.docs.add(doc)
            if on_page:
                on_page(rep.done, total)
        if doc in rep.docs:
            apply_figs(conn, doc)
            if after_doc:
                after_doc(doc)
        if should_stop() or (limit is not None and rep.done >= limit):
            break
    return rep


def apply_figs(conn: sqlcipher3.Connection, sha: str) -> int:
    """그림 설명을 'figure' 청크로 반영 (기존 것은 교체). 재추출 뒤에도 불러 복원한다."""
    ensure_schema(conn)
    rows = conn.execute(
        "SELECT page_no, text FROM page_figs WHERE sha256=? AND text != '' ORDER BY page_no", (sha,)
    ).fetchall()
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
            conn.execute(
                "INSERT INTO chunks(sha256, page_no, seq, heading_path, text, chunk_type) "
                "VALUES (?,?,?,?,?,?)",
                (sha, page_no, seq, head[0] if head else "", text[:1500], CHUNK_TYPE),
            )
            seq += 1
    return len(rows)


def fig_summary(conn: sqlcipher3.Connection) -> dict[str, int]:
    ensure_schema(conn)
    done, described = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(text != ''), 0) FROM page_figs"
    ).fetchone()
    return {"done": done, "described": described}
