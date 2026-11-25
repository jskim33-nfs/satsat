"""외부 LLM 어댑터 (OpenAI·Anthropic) — 기본 비활성 (SECURITY.md 4절).

- 설정 `SATSAT_EXTERNAL_MODELS_ENABLED=false`(기본)면 생성자에서 예외 → 실수로도 호출되지 않는다.
- 1차 시제품에서는 실제 호출을 구현하지 않는다 (PRD 7절). 켜도 NotImplementedError.
- 구현할 때도 문서 단위 external_ok 플래그가 있는 근거만 보낼 수 있어야 한다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from satsat.config import Settings
from satsat.models.base import ExternalModelsDisabledError, ModelResult


class _ExternalChat:
    provider = ""
    is_external = True

    def __init__(self, settings: Settings, model: str) -> None:
        if not settings.external_models_enabled:
            raise ExternalModelsDisabledError(
                f"외부 모델({self.provider})은 꺼져 있습니다 (자료 외부 전송 방지, 기본 비활성)."
            )
        self.model_id = f"{self.provider}:{model}"

    def generate(
        self,
        messages: Sequence[dict[str, str]],
        *,
        images: Sequence[bytes] | None = None,
        schema: dict[str, Any] | None = None,
    ) -> ModelResult:
        raise NotImplementedError("1차 시제품에서는 외부 모델 호출을 구현하지 않습니다.")


class OpenAIChat(_ExternalChat):
    provider = "openai"


class AnthropicChat(_ExternalChat):
    provider = "anthropic"
