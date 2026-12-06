"""질의·문서의 날짜(연·월) 해석 — '2024년 3월', '작년' 같은 질의를 문서 날짜로 맞춘다.

- 문서 날짜: 파일 이름(240715_…, 2024년 …, 2024-03-…) → 없으면 첫 쪽 앞부분의 첫 날짜.
  보고서·보도자료·집계표는 머리에 작성일·기준일이 오므로 첫 날짜가 문서 날짜에 가깝다.
  검색 순위엔 연·월만(doc_period), API엔 일까지·출처와 함께(doc_date, D-46 — PREP이 시점 판단에).
- 질의 날짜: 'YYYY년', 'YYYY.M.', 'YYYY-MM', '작년·지난해·올해·금년·재작년' (+ 'M월').
분야 무관 (PRD-8). 상대 표현은 오늘 날짜 기준.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

HEAD_CHARS = 600  # 첫 쪽에서 날짜를 찾을 앞부분 길이
_FULL = re.compile(r"(?<!\d)(20\d\d)\s*(?:년|[.\-/])\s*(\d{1,2})(?:\s*월|[.\-/])")
_YEAR = re.compile(r"(?<!\d)(20\d\d)\s*년")
_YYMMDD = re.compile(r"(?<!\d)(\d\d)(0[1-9]|1[0-2])([0-2]\d|3[01])[_\s]")
_ISO = re.compile(r"(?<!\d)(20\d\d)(0[1-9]|1[0-2])([0-2]\d|3[01])(?!\d)")
_RELATIVE = {"재작년": -2, "작년": -1, "지난해": -1, "올해": 0, "금년": 0}
_MONTH = re.compile(r"(?<!\d)(\d{1,2})\s*월")


@dataclass(frozen=True)
class Period:
    year: int
    month: int | None = None


def _valid(y: int, m: int | None) -> Period | None:
    if not 2000 <= y <= 2099:
        return None
    return Period(y, m if m and 1 <= m <= 12 else None)


@dataclass(frozen=True)
class DocDate:
    """문서 날짜(D-46). 일·월이 없으면 None — 아는 만큼만. source = 어디서 알았나(title | body)."""

    year: int
    month: int | None = None
    day: int | None = None
    source: str = "body"

    @property
    def iso(self) -> str:
        """'2025-11-05' · '2025-11' · '2025' (아는 만큼)."""
        out = f"{self.year:04d}"
        if self.month:
            out += f"-{self.month:02d}"
            if self.day:
                out += f"-{self.day:02d}"
        return out

    @property
    def period(self) -> Period:
        return Period(self.year, self.month)


# 월 뒤의 일: '3. 14.' · '07-19' · '3월 12일'. '3월 5개 시군'의 5는 일이 아님
_DAY = re.compile(r"\s*(\d{1,2})(?:\s*일|(?=[.\s)\],·~:]|$))")


def _doc_date(y: int, m: int | None, d: int | None, source: str) -> DocDate | None:
    p = _valid(y, m)
    if p is None:
        return None
    if p.month is None or d is None:
        return DocDate(p.year, p.month, None, source)
    try:
        date(p.year, p.month, d)
    except ValueError:
        d = None
    return DocDate(p.year, p.month, d, source)


def doc_date(title: str, head_text: str) -> DocDate | None:
    """문서 날짜: 파일 이름 먼저, 없으면 본문 앞부분의 첫 날짜."""
    for m in (_YYMMDD.match(title), _ISO.search(title)):
        if m:
            y = int(m.group(1))
            return _doc_date(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(3)), "title")
    for text, source in ((title, "title"), (head_text[:HEAD_CHARS], "body")):
        full = _FULL.search(text)
        year = _YEAR.search(text)
        if full and (not year or full.start() <= year.start()):
            day = _DAY.match(text, full.end())
            return _doc_date(int(full.group(1)), int(full.group(2)),
                             int(day.group(1)) if day else None, source)  # fmt: skip
        if year:
            return _doc_date(int(year.group(1)), None, None, source)
    return None


def doc_period(title: str, head_text: str) -> Period | None:
    """문서 날짜(연·월) — 검색에서 질의 날짜와 맞출 때. doc_date에서 일만 뺀 것."""
    d = doc_date(title, head_text)
    return d.period if d else None


def query_period(query: str, today: date) -> Period | None:
    """질의가 가리키는 연(·월). 없으면 None."""
    full = _FULL.search(query)
    if full:
        return _valid(int(full.group(1)), int(full.group(2)))
    year = None
    m = _YEAR.search(query) or re.search(r"(?<!\d)(20\d\d)(?!\d)", query)
    if m:
        year = int(m.group(1))
    else:
        for word, delta in _RELATIVE.items():
            if word in query:
                year = today.year + delta
                break
    if year is None:
        return None
    month = _MONTH.search(query)
    return _valid(year, int(month.group(1)) if month else None)


def match_level(doc: Period | None, want: Period) -> int:
    """2 = 연·월 일치, 1 = 연 일치, 0 = 다름·모름."""
    if doc is None or doc.year != want.year:
        return 0
    if want.month is not None and doc.month == want.month:
        return 2
    return 1
