"""페이지 줄 → 제목 경로·캡션·청크 (분야와 무관한 일반 문서 규칙만).

- 제목: PDF 책갈피가 있으면 그것만 쓴다. 없으면 글자 크기와 번호 형식(제1장, Ⅰ., 1.2 …)으로 추정.
- 머리말·꼬리말·쪽 번호처럼 여러 페이지에 반복되는 줄은 청크에서 뺀다 (페이지 원문에는 남김).
- 캡션("사진 3", "그림 2-1", "표 4", "Fig. 5")은 따로 청크로 만든다 → 사진 참조 연결(P1)의 기반.
- 청크는 페이지를 넘지 않는다 (근거 = 문서 + 쪽 번호).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from satsat.extract.pdftext import Line, PageLines, TocEntry

TARGET_CHARS = 500  # 이 길이를 넘으면 줄 경계에서 청크를 끊는다
MAX_CHARS = 1000  # 한 줄이 이보다 길면 문장 경계에서 자른다
MIN_CHARS = 40  # 이보다 짧은 본문 조각은 앞 청크에 붙인다
MAX_HEADING_CHARS = 60
MAX_HEADING_LEVELS = 4
PATH_SEP = " > "
PAGE_NO_EDGE = 2  # 쪽 번호로 볼 수 있는 줄: 페이지 위·아래 끝에서 이 줄 수 안쪽

CAPTION_RE = re.compile(
    r"^[\[<(〈【]?\s*(사진|그림|표|도표|도면|Fig\.?|Figure|Table|Photo)\s*\.?\s*"
    r"[0-9ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+(?:\s*[.\-–]\s*[0-9]+)*(?![0-9])",
    re.IGNORECASE,
)
PAGE_NO_RE = re.compile(
    r"^(?:[-–—·\s]*\d{1,4}[-–—·\s]*|\d{1,4}\s*/\s*\d{1,4}|p\.?\s*\d{1,4}|page\s*\d{1,4})$",
    re.IGNORECASE,
)
# 강한 번호 형식: 본문 글자 크기여도 제목으로 본다
STRONG_HEADING_RE = re.compile(r"^(제\s*\d+\s*[편장절관]|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\s*[.．])\s*\S")
# 약한 번호 형식: 본문보다 조금이라도 클 때만 제목
WEAK_HEADING_RE = re.compile(r"^(\d+(?:\.\d+){0,3}\.?|[가-하]\s*[.．]|\d+\))\s+\S")
_LETTER_RE = re.compile(r"[^\W\d_]")  # 숫자·기호가 아닌 글자 (한글·영문 등)
_SENTENCE_END = ("다.", "요.", "음.", "함.", "임.", "됨.", ".", "?", "!")


@dataclass(frozen=True)
class Chunk:
    page_no: int
    seq: int  # 문서 안 순서
    heading_path: str
    text: str
    chunk_type: str  # body | caption | notes


def _key(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", "", text))


def running_lines(pages: list[PageLines], edge: int = 2) -> set[str]:
    """여러 페이지의 위·아래 가장자리에 반복되는 줄(머리말·꼬리말)의 키."""
    if len(pages) < 4:
        return set()
    counts: Counter[str] = Counter()
    for p in pages:
        lines = p.lines
        n = edge if len(lines) > edge * 2 else 1  # 줄이 적은 페이지는 맨 위·아래 한 줄만
        edges = {
            _key(ln.text) for ln in (*lines[:n], *lines[-n:]) if len(ln.text) <= MAX_HEADING_CHARS
        }
        # 글자 없이 숫자·기호뿐인 줄은 머리말로 보지 않는다 — 키에서 숫자가 모두 '#'이 되어
        # 표의 숫자 행이 통째로 지워진다 (쪽 번호는 is_page_number가 따로 거른다)
        counts.update(k for k in edges if _LETTER_RE.search(k))
    need = max(3, len(pages) // 2)
    return {k for k, n in counts.items() if n >= need}


def is_page_number(text: str) -> bool:
    return bool(PAGE_NO_RE.match(text.strip()))


def is_caption(text: str) -> bool:
    return bool(CAPTION_RE.match(text.strip())) and len(text) <= 200


def body_size(pages: Iterable[PageLines]) -> float:
    """글자 수로 가중한 대표 본문 글자 크기."""
    weighted: Counter[float] = Counter()
    for p in pages:
        for ln in p.lines:
            if ln.size > 0:
                weighted[ln.size] += len(ln.text)
    return weighted.most_common(1)[0][0] if weighted else 0.0


def heading_levels(pages: list[PageLines], running: set[str] | None = None) -> dict[float, int]:
    """제목 후보의 글자 크기 → 단계(0이 가장 큼). 머리말처럼 반복되는 줄은 제외."""
    running = running or set()
    base = body_size(pages)
    if base <= 0:
        return {}
    sizes = sorted(
        {
            round(ln.size * 2) / 2
            for p in pages
            for ln in p.lines
            if ln.size >= base * 1.15 and _heading_shape(ln.text) and _key(ln.text) not in running
        },
        reverse=True,
    )
    return {s: i for i, s in enumerate(sizes[: MAX_HEADING_LEVELS - 1])}


def _heading_shape(text: str) -> bool:
    t = text.strip()
    return (
        2 <= len(t) <= MAX_HEADING_CHARS
        and not t.endswith(_SENTENCE_END)
        and not is_page_number(t)
        and not is_caption(t)
    )


def heuristic_heading(line: Line, base: float, levels: dict[float, int]) -> int | None:
    """제목이면 단계, 아니면 None."""
    if not _heading_shape(line.text):
        return None
    size = round(line.size * 2) / 2
    if size in levels:
        return levels[size]
    deepest = len(levels)
    if STRONG_HEADING_RE.match(line.text):
        return min(deepest, MAX_HEADING_LEVELS - 1)
    if base > 0 and line.size >= base * 1.05 and WEAK_HEADING_RE.match(line.text):
        return min(deepest, MAX_HEADING_LEVELS - 1)
    return None


_TOP_NUMBER_RE = re.compile(r"^(\d{1,2})\s*[.．]\s+\S")
MAX_OUTLINE_CHARS = 40


def numbered_outline(
    pages: list[PageLines], running: set[str] | None = None
) -> set[tuple[int, int]]:
    """본문 크기의 "1. 2. 3." 최상위 번호 제목 (쪽 번호, 줄 위치).

    한글 SOP처럼 제목이 본문과 같은 크기·굵기 정보 없이 번호로만 구분되는 문서용.
    문서 전체에서 1부터 차례로 이어지는 번호만 제목으로 보고,
    중간에 1부터 다시 시작하는 번호 목록(하위 목록)은 건너뛴다.
    """
    running = running or set()
    chain: list[tuple[int, int]] = []
    expected, sub_expected = 1, None
    for page in pages:
        for idx, ln in enumerate(page.lines):
            t = ln.text
            m = _TOP_NUMBER_RE.match(t)
            if (
                not m
                or len(t) > MAX_OUTLINE_CHARS
                or t.endswith(_SENTENCE_END)
                or _key(t) in running
            ):
                continue
            n = int(m.group(1))
            if sub_expected is not None and n == sub_expected:
                sub_expected += 1  # 하위 목록이 이어짐
            elif n == expected:
                chain.append((page.page_no, idx))
                expected += 1
                sub_expected = None
            elif n == 1 and chain:
                sub_expected = 2  # 1부터 다시 시작 → 하위 목록
    return set(chain) if len(chain) >= 3 else set()


def _split_long(text: str) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text]
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?。])\s+|(?<=다\.)", text):
        if not sent:
            continue
        if cur and len(cur) + len(sent) > TARGET_CHARS:
            parts.append(cur.strip())
            cur = ""
        cur += sent if not cur else " " + sent
        while len(cur) > MAX_CHARS:  # 문장 경계가 없는 아주 긴 줄
            parts.append(cur[:TARGET_CHARS])
            cur = cur[TARGET_CHARS:]
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


class _Builder:
    def __init__(self) -> None:
        self.chunks: list[Chunk] = []
        self.buf: list[str] = []
        self.stack: list[str] = []

    @property
    def path(self) -> str:
        return PATH_SEP.join(self.stack)

    def set_heading(self, level: int, title: str) -> None:
        self.stack = [*self.stack[:level], title]

    def add(self, page_no: int, text: str, chunk_type: str) -> None:
        for part in _split_long(text):
            self.chunks.append(Chunk(page_no, len(self.chunks), self.path, part, chunk_type))

    def flush(self, page_no: int) -> None:
        text = " ".join(self.buf).strip()
        self.buf.clear()
        if not text:
            return
        last = self.chunks[-1] if self.chunks else None
        if (
            len(text) < MIN_CHARS
            and last is not None
            and last.page_no == page_no
            and last.chunk_type == "body"
            and last.heading_path == self.path
            and len(last.text) + len(text) <= MAX_CHARS
        ):
            self.chunks[-1] = Chunk(
                page_no, last.seq, last.heading_path, f"{last.text} {text}", "body"
            )
            return
        self.add(page_no, text, "body")


def build_chunks(
    pages: list[PageLines],
    toc: list[TocEntry] | None = None,
    notes: dict[int, str] | None = None,
) -> list[Chunk]:
    toc = toc or []
    notes = notes or {}
    running = running_lines(pages)
    base = body_size(pages)
    levels = {} if toc else heading_levels(pages, running)
    outline = set() if toc else numbered_outline(pages, running)
    outline_level = min(len(levels), MAX_HEADING_LEVELS - 1)
    toc_by_page: dict[int, list[TocEntry]] = {}
    for e in toc:
        toc_by_page.setdefault(e.page_no, []).append(e)
    min_toc_level = min((e.level for e in toc), default=0)

    b = _Builder()
    for page in pages:
        pending = list(toc_by_page.get(page.page_no, []))
        # 이 페이지 줄과 맞지 않는 책갈피는 페이지 시작에서 적용
        line_keys = {_norm(ln.text) for ln in page.lines}
        for e in [e for e in pending if _norm(e.title) not in line_keys]:
            b.set_heading(min(e.level - min_toc_level, MAX_HEADING_LEVELS - 1), e.title)
            pending.remove(e)

        last = len(page.lines) - 1
        for idx, ln in enumerate(page.lines):
            text = ln.text
            at_edge = idx < PAGE_NO_EDGE or last - idx < PAGE_NO_EDGE  # 쪽 번호는 위·아래 끝에만
            if (at_edge and is_page_number(text)) or _key(text) in running:
                continue
            match = next((e for e in pending if _norm(e.title) == _norm(text)), None)
            if match:
                level = min(match.level - min_toc_level, MAX_HEADING_LEVELS - 1)
            elif toc:
                level = None
            elif (page.page_no, idx) in outline:
                level = outline_level
            else:
                level = heuristic_heading(ln, base, levels)
            if level is not None:
                # 짧은 제목 줄만 쌓였으면 끊지 않고 다음 줄과 한 조각으로 — 표 칸('주무관 홍길동')이
                # 글자 크기로 제목처럼 보여 한 줄짜리 조각이 되면 BM25 길이 보정으로 점수가 부푼다
                if sum(len(s) + 1 for s in b.buf) >= MIN_CHARS:
                    b.flush(page.page_no)
                if match:
                    pending.remove(match)
                b.set_heading(level, text)
                b.buf.append(text)
                continue
            if is_caption(text):
                b.flush(page.page_no)
                b.add(page.page_no, text, "caption")
                continue
            b.buf.append(text)
            if sum(len(s) + 1 for s in b.buf) >= TARGET_CHARS:
                b.flush(page.page_no)
        b.flush(page.page_no)
        note = " ".join((notes.get(page.page_no) or "").split())
        if note:
            b.add(page.page_no, note, "notes")
    return b.chunks
