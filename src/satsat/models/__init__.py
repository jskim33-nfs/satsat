"""LLM·VLM·임베딩 어댑터 (local / openai / anthropic). 외부 어댑터는 기본 비활성."""

from satsat.models.base import (
    ChatModel,
    Embedder,
    ExternalModelsDisabledError,
    ModelError,
    ModelResult,
    l2_normalize,
)
from satsat.models.ollama import OllamaChat, OllamaClient, OllamaEmbedder
from satsat.models.registry import EMBEDDERS, make_chat, make_embedder

__all__ = [
    "EMBEDDERS", "ChatModel", "Embedder", "ExternalModelsDisabledError", "ModelError",
    "ModelResult", "OllamaChat", "OllamaClient", "OllamaEmbedder", "l2_normalize", "make_chat",
    "make_embedder",
]  # fmt: skip
