"""모델 이름 → 어댑터. 새 모델은 여기에 한 줄 추가한다.

임베딩 키(EMBEDDERS의 키)는 색인 이름으로도 쓰인다 — 키를 바꾸면 그 벡터 색인을 다시 만든다.
"""

from __future__ import annotations

from collections.abc import Callable

from satsat.config import Settings
from satsat.models.base import ChatModel, Embedder, Reranker
from satsat.models.external import AnthropicChat, OpenAIChat
from satsat.models.ollama import OllamaChat, OllamaClient, OllamaEmbedder

# Qwen3-Embedding은 질의에 지시문을 붙이고 문서에는 붙이지 않는다 (모델 설명서의 기본 형식)
_QWEN3_QUERY = (
    "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"
)

EMBEDDERS: dict[str, Callable[[OllamaClient], Embedder]] = {
    "bge-m3": lambda c: OllamaEmbedder("bge-m3", client=c),
    "qwen3-embedding-4b": lambda c: OllamaEmbedder(
        "qwen3-embedding:4b", client=c, query_prompt=_QWEN3_QUERY
    ),
}


RERANKERS = ("qwen3-reranker", "bge-reranker")  # 재정렬 모델 (D-35 실험, 로컬만)


def make_reranker(key: str) -> Reranker:
    if key == "qwen3-reranker":
        from satsat.models.rerank_ollama import OllamaReranker

        return OllamaReranker()
    if key == "bge-reranker":
        from satsat.models.rerank_onnx import OnnxReranker

        return OnnxReranker()
    raise KeyError(f"알 수 없는 재정렬 모델: {key} (가능: {', '.join(RERANKERS)})")


STTS = ("whisper",)  # 음성 인식 (D-39, 이 PC에서만)


def make_stt(key: str, *, hotwords: str = ""):  # noqa: ANN201 — WhisperSTT (선택 의존성)
    if key == "whisper":
        from satsat.models.stt import WhisperSTT

        return WhisperSTT(hotwords=hotwords)
    raise KeyError(f"알 수 없는 음성 인식 모델: {key} (가능: {', '.join(STTS)})")


def make_embedder(key: str, client: OllamaClient | None = None) -> Embedder:
    if key not in EMBEDDERS:
        raise KeyError(f"알 수 없는 임베딩 모델: {key} (가능: {', '.join(EMBEDDERS)})")
    return EMBEDDERS[key](client or OllamaClient())


def make_chat(settings: Settings, name: str, client: OllamaClient | None = None) -> ChatModel:
    """'ollama:<모델>' · 'openai:<모델>' · 'anthropic:<모델>'. 외부는 설정이 꺼져 있으면 예외."""
    provider, _, model = name.partition(":")
    if not model:
        raise ValueError("모델 이름은 '<제공자>:<모델>' 형식입니다.")
    if provider == "ollama":
        return OllamaChat(model, client=client or OllamaClient())
    if provider == "openai":
        return OpenAIChat(settings, model)
    if provider == "anthropic":
        return AnthropicChat(settings, model)
    raise ValueError(f"알 수 없는 제공자: {provider}")
