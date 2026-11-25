"""BM25 (Okapi). 메모리 역색인, 가중 질의 지원 (용어 사전 확장어는 낮은 가중치).

디스크에 따로 저장하지 않는다. 토큰은 암호화 DB에 캐시돼 있어 시작할 때 수 초 안에 다시 만든다.
"""

from __future__ import annotations

import heapq
import math
from array import array
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

K1 = 1.2
B = 0.75


@dataclass(frozen=True)
class Hit:
    key: int  # 색인에 넣을 때 준 키 (청크 ID 등)
    score: float


class Bm25Index:
    def __init__(self, k1: float = K1, b: float = B) -> None:
        self.k1, self.b = k1, b
        self._keys: array = array("q")
        self._lengths: array = array("I")
        self._postings: dict[str, tuple[array, array]] = {}  # 토큰 → (문서 위치, 빈도)
        self._total_len = 0

    def __len__(self) -> int:
        return len(self._keys)

    @classmethod
    def build(cls, docs: Iterable[tuple[int, Sequence[str]]], **kw) -> Bm25Index:
        idx = cls(**kw)
        for key, tokens in docs:
            idx.add(key, tokens)
        return idx

    def add(self, key: int, tokens: Sequence[str]) -> None:
        pos = len(self._keys)
        self._keys.append(key)
        self._lengths.append(len(tokens))
        self._total_len += len(tokens)
        for tok, tf in Counter(tokens).items():
            entry = self._postings.get(tok)
            if entry is None:
                entry = self._postings[tok] = (array("I"), array("H"))
            entry[0].append(pos)
            entry[1].append(min(tf, 65535))

    def df(self, token: str) -> int:
        entry = self._postings.get(token)
        return len(entry[0]) if entry else 0

    def idf(self, token: str) -> float:
        n, df = len(self._keys), self.df(token)
        return math.log(1 + (n - df + 0.5) / (df + 0.5)) if df else 0.0

    def search(
        self,
        query: Mapping[str, float] | Sequence[str],
        k: int = 100,
        allowed: set[int] | None = None,
    ) -> list[Hit]:
        """query: 토큰 목록 또는 {토큰: 가중치}. allowed가 있으면 그 키만 (필터)."""
        if not isinstance(query, Mapping):
            query = dict(Counter(query))
        n = len(self._keys)
        if n == 0:
            return []
        avg = self._total_len / n
        scores: dict[int, float] = {}
        k1, b, lengths = self.k1, self.b, self._lengths
        for tok, weight in query.items():
            entry = self._postings.get(tok)
            if entry is None or weight <= 0:
                continue
            w = weight * self.idf(tok)
            positions, tfs = entry
            for pos, tf in zip(positions, tfs, strict=True):
                denom = tf + k1 * (1 - b + b * lengths[pos] / avg)
                scores[pos] = scores.get(pos, 0.0) + w * tf * (k1 + 1) / denom
        keys = self._keys
        items = (
            (s, keys[p]) for p, s in scores.items() if allowed is None or keys[p] in allowed
        )
        top = heapq.nlargest(k, items)
        return [Hit(key, score) for score, key in top]
