"""용어 사전 질의 확장.

질의에서 사전 표기를 찾아 같은 뜻의 다른 표기(대표어·동의어·영문·약어)와 관련어 토큰을 더한다.
- 가중치: 원래 질의 1.0 > 같은 뜻 표기 SYNONYM_WEIGHT > 관련어 RELATED_WEIGHT.
- 한 토큰에 여러 가중치가 붙으면 더하지 않고 최댓값 — 표기가 많은 용어가 질의를 압도하지 않게.
- 비교는 공백 무시. 영문·숫자 표기는 낱말 경계가 맞아야 한다 (짧은 약어 오탐 방지).
가중치는 임시값이며 평가셋으로 조정한다 (EVALUATION.md 실험표).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from satsat.domain.models import Glossary, Term, normalize_surface
from satsat.index.tokenizer import KoreanTokenizer

QUERY_WEIGHT = 1.0
SYNONYM_WEIGHT = 0.6
RELATED_WEIGHT = 0.3
VARIANT_WEIGHT = 0.8  # 표기 변형(같은 낱말의 다른 표기) — 사전 동의어보다 가깝다

_ASCII_RE = re.compile(r"^[a-z0-9][a-z0-9.+\-/]*$")


@dataclass(frozen=True)
class TermMatch:
    surface: str  # 질의에서 찾은 표기 (사전에 적힌 형태)
    canonical: str


@dataclass
class ExpandedQuery:
    text: str
    weights: dict[str, float] = field(default_factory=dict)
    matches: list[TermMatch] = field(default_factory=list)
    variants: list[tuple[str, str]] = field(default_factory=list)  # (질의 표기, 자료 표기)

    @property
    def added(self) -> list[str]:
        """원래 질의에 없던, 확장으로 들어온 토큰."""
        return [t for t, w in self.weights.items() if w < QUERY_WEIGHT]


class QueryExpander:
    def __init__(self, glossary: Glossary, tokenizer: KoreanTokenizer) -> None:
        self.tokenizer = tokenizer
        # (정규화 표기, 원래 표기, 용어) — 긴 표기부터 찾아 겹치는 짧은 표기는 건너뛴다
        entries = [(normalize_surface(s), s, t) for t in glossary.terms for s in t.surfaces()]
        self._entries = sorted(entries, key=lambda e: -len(e[0]))
        self._by_name: dict[str, Term] = {t.canonical: t for t in glossary.terms}
        self._surface_tokens: dict[str, list[str]] = {}

    def _tokens(self, surface: str) -> list[str]:
        cached = self._surface_tokens.get(surface)
        if cached is None:
            cached = self._surface_tokens[surface] = self.tokenizer.tokenize(surface)
        return cached

    def find_terms(self, text: str) -> list[TermMatch]:
        """질의에 나온 사전 용어. 긴 표기 우선, 이미 잡힌 글자와 겹치는 짧은 표기는 제외."""
        compact = normalize_surface(text)
        lowered = unicodedata.normalize("NFKC", text).lower()
        taken = [False] * len(compact)
        seen: set[str] = set()
        found: list[TermMatch] = []
        for key, surface, term in self._entries:
            if term.canonical in seen:
                continue
            if _ASCII_RE.fullmatch(key):
                # 영문·숫자: 낱말 경계 필요, 단어 사이 공백은 있어도 없어도 된다
                pat = r"\s*".join(re.escape(w) for w in surface.lower().split())
                if not re.search(rf"(?<![a-z0-9]){pat}(?![a-z0-9])", lowered):
                    continue
            else:
                start = compact.find(key)
                while start >= 0 and any(taken[start : start + len(key)]):
                    start = compact.find(key, start + 1)
                if start < 0:
                    continue
                taken[start : start + len(key)] = [True] * len(key)
            seen.add(term.canonical)
            found.append(TermMatch(surface, term.canonical))
        return found

    def expand(self, text: str) -> ExpandedQuery:
        weights: dict[str, float] = {}

        def put(tokens: list[str], w: float) -> None:
            for tok in tokens:
                if weights.get(tok, 0.0) < w:
                    weights[tok] = w

        put(self.tokenizer.tokenize(text), QUERY_WEIGHT)
        matches = self.find_terms(text)
        for m in matches:
            term = self._by_name[m.canonical]
            for s in term.surfaces():
                put(self._tokens(s), SYNONYM_WEIGHT)
            for r in term.related:
                put(self._tokens(r), RELATED_WEIGHT)
        return ExpandedQuery(text, weights, matches)
