"""질의 ↔ 외부 자료 레코드 맞추기 (로컬만, 질의는 밖으로 나가지 않음).

- 레코드의 표기(keys: 제품명·브랜드·모델명 등, 커넥터가 가중치를 줌)가 질의 안에 있으면 맞음.
- 질의에서 찾은 용어 사전 용어의 표기(대표어·동의어, 낮게 관련어)가 레코드 표기와 **같으면**
  맞음 — 예: 브랜드 A 질의 → 사전 관련어 '제품 B' → 제품명이 '제품 B'인 레코드.
  부분 일치는 쓰지 않는다(짧은 일반어가 그 낱말을 품은 제품명을 모두 끌어오지 않게).
- 비교는 NFKC·소문자·공백과 기호(-_./·()) 제거. 영문·숫자만인 표기는 4자 이상(영문과 숫자가
  섞이면 2자 이상, 예: 'K5')이고 앞뒤가 영문·숫자가 아니어야 한다(짧은 약어·모델 번호 조각
  오탐 방지). 한글 표기는 2자 이상이고, 2자 표기는 질의의 낱말 하나와 같아야 한다
  (조사만 붙은 것 포함) — 다른 낱말 속 두 글자 오탐 방지.
- 맞은 레코드 안에서는 질의의 나머지 낱말(표기에 쓰이지 않은 것, 예: 제품명 뒤의 '화재')이
  레코드 내용(fields 값)에 있으면 조금 올린다 — 같은 제품의 여러 리콜 중 질의 상황에 맞는 것 먼저.
  표기가 맞지 않은 레코드는 내용만으로는 맞지 않는다.
점수는 맞은 표기 가중치의 최댓값(+사전 맞춤, +내용 맞춤), 같은 점수는 최근 공표일 먼저.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from satsat.sources import ExternalRecord

_STRIP_RE = re.compile(r"[\s\-_./·()\[\]㈜]+")
_ASCII_RE = re.compile(r"^[a-z0-9]+$")
_ALNUM = re.compile(r"[a-z0-9]")
_MIXED = re.compile(r"(?=.*[a-z])(?=.*[0-9])[a-z0-9]+")
_WORD_SPLIT = re.compile(r"[\s,.;:!?/]+")
# 2자 표기 뒤에 붙어도 같은 낱말로 보는 조사 (한국어 문법, 분야와 무관)
_PARTICLES = {"", "은", "는", "이", "가", "을", "를", "의", "에", "로", "도", "와", "과", "만"}
_PARTICLES |= {"으로", "에서"}
SHORT = 2
TERM_WEIGHT = 1.0  # 사전 표기가 레코드 표기와 같을 때 (더함)
RELATED_WEIGHT = 0.6  # 사전 관련어가 레코드 표기와 같을 때 (더함)
CONTEXT_WEIGHT = 0.5  # 나머지 낱말 하나가 내용에 있을 때 (더함)
CONTEXT_MAX = 0.9  # 내용 맞춤 상한 — 표기 가중치 한 단계(1, 예: 브랜드 3·제품 2)보다 작게
MAX_ITEMS = 5


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).lower()
    t = t.replace("(주)", "").replace("주식회사", "")
    return _STRIP_RE.sub("", t)


def usable(key: str) -> bool:
    if _ASCII_RE.fullmatch(key):
        # 4자 이상, 또는 영문과 숫자가 섞인 2~3자(예: 모델명 'K5') — 앞뒤 경계는 _contains가 봄
        return len(key) >= 4 or (len(key) >= 2 and bool(_MIXED.fullmatch(key)))
    return len(key) >= 2


def _contains(hay: str, key: str) -> bool:
    """hay(정규화)에 key(정규화)가 있는가. 영문·숫자 표기는 앞뒤가 영문·숫자가 아니어야 한다."""
    if not _ASCII_RE.fullmatch(key):
        return key in hay
    start = hay.find(key)
    while start >= 0:
        end = start + len(key)
        before = hay[start - 1] if start else ""
        after = hay[end] if end < len(hay) else ""
        if not _ALNUM.match(before) and not _ALNUM.match(after):
            return True
        start = hay.find(key, start + 1)
    return False


def _date_num(published: str) -> int:
    digits = published.replace("-", "")
    return int(digits) if digits.isdigit() else 0


def _short_hit(words: list[str], key: str) -> bool:
    return any(w.startswith(key) and w[len(key) :] in _PARTICLES for w in words)


def _stem(word: str) -> str:
    """낱말 끝 조사 하나를 뗀다 ('화재가' → '화재'). 남는 게 2자 미만이면 그대로."""
    for p in sorted(_PARTICLES, key=len, reverse=True):
        if p and word.endswith(p) and len(word) - len(p) >= 2:
            return word[: -len(p)]
    return word


def _context_score(words: list[str], keys: list[tuple[str, float]], text: str) -> float:
    hits = 0
    for w in dict.fromkeys(words):
        if len(w) < 2 or any(w in k or k in w for k, _ in keys):
            continue  # 표기(제품명·브랜드 등)로 이미 쓴 낱말
        if w in text or _stem(w) in text:
            hits += 1
    return min(CONTEXT_MAX, hits * CONTEXT_WEIGHT)


class ExternalMatcher:
    def __init__(self, records: Iterable[ExternalRecord]) -> None:
        self.entries: list[tuple[ExternalRecord, list[tuple[str, float]], frozenset[str], str]] = []
        for r in records:
            keys = [(k, w) for k, w in ((norm(s), w) for s, w in r.keys) if usable(k)]
            text = norm(" ".join(v for _, v in r.fields))
            self.entries.append((r, keys, frozenset(k for k, _ in keys), text))

    def __len__(self) -> int:
        return len(self.entries)

    def match(
        self,
        query: str,
        terms: Iterable[str] = (),
        related: Iterable[str] = (),
    ) -> tuple[list[ExternalRecord], int]:
        """(상위 레코드, 맞은 전체 건수). terms·related는 질의에서 찾은 사전 용어의 표기."""
        q = norm(query)
        if not q:
            return [], 0
        words = [w for w in (norm(x) for x in _WORD_SPLIT.split(query)) if w]
        term_keys = {k for k in (norm(t) for t in terms) if usable(k)}
        rel_keys = {k for k in (norm(t) for t in related) if usable(k)} - term_keys
        scored: list[tuple[float, int, ExternalRecord]] = []
        for rec, keys, key_set, text in self.entries:
            score = max(
                (
                    w
                    for k, w in keys
                    if (_short_hit(words, k) if len(k) <= SHORT else _contains(q, k))
                ),
                default=0.0,
            )
            if key_set & term_keys:
                score += TERM_WEIGHT
            elif key_set & rel_keys:
                score += RELATED_WEIGHT
            if score > 0:
                score += _context_score(words, keys, text)
                scored.append((score, _date_num(rec.published), rec))
        scored.sort(key=lambda s: (-s[0], -s[1]))
        return [s[2] for s in scored[:MAX_ITEMS]], len(scored)
