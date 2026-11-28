"""모델 어댑터 인터페이스 (ARCHITECTURE 6절).

엔진은 이 인터페이스만 안다. 모델을 바꿔도 호출하는 쪽 코드는 그대로다.
- Embedder: 문서·질의를 벡터로. model_id·version은 색인에 기록한다 (모델이 바뀌면 그 색인만 재구축).
- ChatModel: 답변·태깅용 생성 모델.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np


class ModelError(RuntimeError):
    """모델 서버 연결·응답 오류. 메시지에 입력 원문을 넣지 않는다."""


class ExternalModelsDisabledError(ModelError):
    """외부 모델 어댑터가 설정에서 꺼져 있을 때 (기본값)."""


class Embedder(Protocol):
    model_id: str
    version: str
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """(len(texts), dim) float32, 행마다 L2 정규화."""
        ...

    def embed_query(self, text: str) -> np.ndarray:
        """(dim,) float32, L2 정규화. 질의용 지시문이 필요한 모델은 여기서 붙인다."""
        ...


@dataclass(frozen=True)
class ModelResult:
    text: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)


class ChatModel(Protocol):
    model_id: str
    is_external: bool

    def generate(
        self,
        messages: Sequence[dict[str, str]],
        *,
        images: Sequence[bytes] | None = None,
        schema: dict[str, Any] | None = None,
    ) -> ModelResult: ...


class Reranker(Protocol):
    """재정렬: 질의와 문서 글을 함께 보고 관련도(0~1)를 매긴다. 검색 상위 몇십 개에만 쓴다."""

    model_id: str

    def score(self, query: str, docs: Sequence[str]) -> list[float]: ...


def l2_normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    norms = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.where(norms == 0, 1.0, norms)
