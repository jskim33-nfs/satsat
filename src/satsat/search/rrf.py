"""순위 기반 결합(RRF, Reciprocal Rank Fusion).

서로 다른 검색기(BM25, 벡터 …)의 점수는 척도가 달라 직접 비교하지 않는다 (CLAUDE.md 기술 규칙).
순위만 쓴다: score(d) = Σ weight_i / (k + rank_i(d)), rank는 1부터.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import TypeVar

K = TypeVar("K", bound=Hashable)

RRF_K = 60


def rrf(
    rankings: Sequence[Sequence[K]],
    *,
    weights: Sequence[float] | None = None,
    k: int = RRF_K,
) -> list[tuple[K, float]]:
    """여러 순위 목록을 합쳐 (키, 점수)를 점수 내림차순으로. 동점이면 먼저 나온 목록·순위 우선."""
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError("weights 길이가 rankings와 다릅니다.")
    scores: dict[K, float] = {}
    first_seen: dict[K, int] = {}
    order = 0
    for ranking, w in zip(rankings, weights, strict=True):
        seen_here: set[K] = set()
        for rank, key in enumerate(ranking, 1):
            if key in seen_here:  # 한 목록 안의 중복은 첫 순위만
                continue
            seen_here.add(key)
            scores[key] = scores.get(key, 0.0) + w / (k + rank)
            if key not in first_seen:
                first_seen[key] = order
                order += 1
    return sorted(scores.items(), key=lambda kv: (-kv[1], first_seen[kv[0]]))
