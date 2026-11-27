"""표 직접 계산: 엑셀 행을 코드로 모아 더해 근거 하나로 붙인다.

모델은 여러 시트(월별 등)의 숫자를 다 보지 못하고(근거 묶음 한도), 더하기도 틀릴 수 있다 →
검색 상위의 엑셀 한 건에서 질문에 나온 행 이름·열 이름이 맞는 칸을 모든 시트에서 모아 더한다.
- 작동: 질문에 '합계·전체·총' 등이 있거나, 맞는 칸이 여러 시트에 걸쳐 있고 질문이 특정 시트를
  짚지 않을 때 ('2025년 훈련 운영 집행액' = 월별 시트 12장의 합).
- 행 조각 형식(extract/sheets.py): "머리글: 값 · 머리글: 값", 제목 경로 = "시트 > 표 제목".
- 합계·소계 행은 빼서 두 번 세지 않는다. 행 이름이 질문에 없으면 계산하지 않는다.
- 결과는 '코드 계산' 근거(시트별 값 + 합계) — 화면에서 원문·AI 요약과 구분. 분야 무관 (PRD-8).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import sqlcipher3

CALC_WORDS = ("합계", "합쳐", "합산", "총액", "총합", "누계", "전체", "모두 더", "다 더", "총 ")
TOTAL_LABELS = ("합계", "소계", "총계", "계", "total")
MAX_DOCS = 2  # 검색 상위에서 볼 엑셀 문서 수
_NUM = re.compile(r"^-?[\d,]+(\.\d+)?$")
CALC_TITLE_SUFFIX = " (코드 계산)"


@dataclass(frozen=True)
class Calc:
    doc_id: str
    page_no: int
    title: str
    label: str  # 행 이름
    column: str  # 열 이름
    total: float
    parts: tuple[tuple[str, float], ...]  # (시트, 값)

    def text(self) -> str:
        fmt = lambda v: f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"  # noqa: E731
        span = (
            f"{self.parts[0][0]}~{self.parts[-1][0]}" if len(self.parts) > 1 else self.parts[0][0]
        )
        lines = [
            f"[코드 계산] {self.title}의 '{self.label}' {self.column}: "
            f"시트 {len(self.parts)}개({span}) 전체 합계 {fmt(self.total)}",
            "(프로그램이 표의 칸을 그대로 더한 값 — 연간·전체 값은 이 합계)",
            "시트별 값:",
        ]
        lines += [f"- {sheet}: {fmt(v)}" for sheet, v in self.parts]
        return "\n".join(lines)


def wants_calc(question: str) -> bool:
    return any(w in question for w in CALC_WORDS)


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def _core(header: str) -> str:
    """열 이름의 단위 괄호를 뗀 핵심 ('인원(명)' → '인원')."""
    return re.sub(r"\(.*?\)", "", header).strip()


def _num(v: str) -> float | None:
    v = v.strip()
    return float(v.replace(",", "")) if _NUM.match(v) else None


def _rows(conn: sqlcipher3.Connection, sha: str) -> list[tuple[str, int, list[tuple[str, str]]]]:
    out = []
    for path, page, text in conn.execute(
        "SELECT heading_path, page_no, text FROM chunks WHERE sha256=? AND chunk_type='sheet_row' "
        "ORDER BY seq",
        (sha,),
    ):
        pairs = []
        for part in text.split(" · "):
            if ": " in part:
                k, v = part.split(": ", 1)
                pairs.append((k.strip(), v.strip()))
        if pairs:
            sheet = (path or "").split(">")[0].strip()
            out.append((sheet, page, pairs))
    return out


def table_calc(
    conn: sqlcipher3.Connection, question: str, doc_ids: Sequence[str], titles: dict[str, str]
) -> Calc | None:
    """검색 순서대로 엑셀 문서에서 계산 가능한 첫 결과."""
    q = _norm(question)
    explicit = wants_calc(question)
    seen = 0
    for sha in dict.fromkeys(doc_ids):
        rows = _rows(conn, sha)
        if not rows:
            continue
        seen += 1
        calc = _calc_doc(sha, rows, q, titles.get(sha, ""))
        if calc and not explicit:
            # 묻지 않았으면: 여러 시트에 걸치고, 질문이 그중 한 시트를 짚지 않을 때만
            sheets = {_norm(s) for s, _ in calc.parts}
            if len(sheets) < 2 or any(s and s in q for s in sheets):
                calc = None
        if calc or seen >= MAX_DOCS:
            return calc
    return None


def _calc_doc(sha: str, rows: list, q: str, title: str) -> Calc | None:
    # 행 이름: 각 행의 첫 칸(글자) 중 질문에 나온 것 — 가장 긴 것
    labels = {pairs[0][1] for _, _, pairs in rows if _num(pairs[0][1]) is None}
    labels = {lb for lb in labels if len(_norm(lb)) >= 2 and _norm(lb) in q
              and _norm(lb) not in TOTAL_LABELS}  # fmt: skip
    if not labels:
        return None
    label = max(labels, key=len)
    # 열 이름: 숫자 값을 가진 열 중 질문에 나온 것 — 가장 긴 것
    headers = {k for _, _, pairs in rows for k, v in pairs[1:] if _num(v) is not None}
    cols = [h for h in headers if len(_norm(_core(h))) >= 2 and _norm(_core(h)) in q]
    if not cols:
        return None
    column = max(cols, key=lambda h: len(_core(h)))
    parts: list[tuple[str, float]] = []
    page = 0
    for sheet, pg, pairs in rows:
        if pairs[0][1] != label:
            continue
        v = next((_num(val) for k, val in pairs if k == column), None)
        if v is None:
            continue
        parts.append((sheet or "시트", v))
        page = page or pg
    if not parts:
        return None
    return Calc(sha, page or 1, title, label, column, sum(v for _, v in parts), tuple(parts))
