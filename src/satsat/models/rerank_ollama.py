"""재정렬 어댑터: Qwen3-Reranker (Ollama, 로컬). D-35 실험.

Ollama에는 재정렬 전용 API가 없어, 모델 카드의 판정 형식(질의·문서 → "yes"/"no")으로 한 낱말만
생성시키고 첫 낱말 확률(logprobs)에서 P(yes) / (P(yes) + P(no))를 점수로 쓴다.
- 주소는 이 PC만 (OllamaClient). 오류 메시지에 질의·문서 원문을 넣지 않는다.
- 문서 여러 개는 스레드로 동시에 보낸다 (Ollama가 차례로 또는 병렬로 처리).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

from satsat.models.base import ModelError
from satsat.models.ollama import DEFAULT_URL, OllamaClient

DEFAULT_MODEL = "dengcao/Qwen3-Reranker-4B:Q5_K_M"
INSTRUCT = "Given a search query, retrieve relevant passages that answer the query"
_PREFIX = (
    "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query "
    'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
    "<|im_start|>user\n"
)
_SUFFIX = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
DOC_CHARS = 1200
WORKERS = 4


class OllamaReranker:
    def __init__(
        self, model: str = DEFAULT_MODEL, *, base_url: str = DEFAULT_URL, timeout: float = 120.0
    ) -> None:
        self.client = OllamaClient(base_url, timeout)
        self.model = model
        self.model_id = f"ollama:{model}"

    def _one(self, query: str, doc: str) -> float:
        prompt = (f"{_PREFIX}<Instruct>: {INSTRUCT}\n<Query>: {query}\n"
                  f"<Document>: {doc[:DOC_CHARS]}{_SUFFIX}")  # fmt: skip
        out = self.client.post("/api/generate", {
            "model": self.model, "prompt": prompt, "raw": True, "stream": False,
            "logprobs": True, "top_logprobs": 20,
            "options": {"num_predict": 1, "temperature": 0},
        })  # fmt: skip
        probs = out.get("logprobs") or []
        if not probs:
            raise ModelError("재정렬 모델이 확률을 돌려주지 않았습니다 (Ollama 버전 확인).")
        cands = probs[0].get("top_logprobs", [])
        p: dict[str, float] = {}
        for t in cands:  # 'yes'·'Yes'·' yes'는 같은 답 — 확률을 더한다
            k = t["token"].strip().lower()
            p[k] = p.get(k, 0.0) + math.exp(t["logprob"])
        floor = math.exp(min((t["logprob"] for t in cands), default=-30.0) - 1.0)
        yes, no = p.get("yes", floor), p.get("no", floor)
        return yes / (yes + no)

    def score(self, query: str, docs: Sequence[str]) -> list[float]:
        with ThreadPoolExecutor(WORKERS) as ex:
            return list(ex.map(lambda d: self._one(query, d), docs))
