"""로컬 Ollama 어댑터 (임베딩·생성). 표준 라이브러리 HTTP만 사용.

- 주소는 이 PC(루프백)만 허용한다 — 로컬 어댑터가 실수로 외부 서버를 부르지 않게.
- 시스템 프록시 설정을 무시한다 (프록시를 거치면 자료가 PC 밖으로 나간다).
- 오류 메시지에 입력 원문을 넣지 않는다.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import urllib.error
import urllib.request
from collections.abc import Iterator, Sequence
from typing import Any
from urllib.parse import urlsplit

import numpy as np

from satsat.models.base import ModelError, ModelResult, l2_normalize

DEFAULT_URL = "http://127.0.0.1:11434"
# 층 수보다 크게 주면 전부 GPU. 옵션이 다르면 Ollama가 다시 올린다 (CPU에 올라 있던 것 → GPU)
GPU_ALL_LAYERS = 999


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class OllamaClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 300.0) -> None:
        parts = urlsplit(base_url)
        if parts.scheme != "http" or not parts.hostname or not _is_loopback(parts.hostname):
            raise ModelError("로컬 모델 서버 주소는 이 PC(127.0.0.1/localhost)만 허용합니다.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise ModelError(f"Ollama {path} 오류 HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ModelError(f"Ollama에 연결할 수 없습니다 ({type(e).__name__}).") from None

    def post_stream(self, path: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """stream=True 응답: 줄마다 JSON 한 개를 돌려준다."""
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                for line in resp:
                    if line.strip():
                        yield json.loads(line)
        except urllib.error.HTTPError as e:
            raise ModelError(f"Ollama {path} 오류 HTTP {e.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ModelError(f"Ollama에 연결할 수 없습니다 ({type(e).__name__}).") from None

    def loaded_models(self) -> set[str]:
        """지금 메모리에 올라가 있는 모델 이름 (/api/ps)."""
        req = urllib.request.Request(self.base_url + "/api/ps")
        try:
            with self._opener.open(req, timeout=10) as resp:
                ps = json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ModelError(f"Ollama에 연결할 수 없습니다 ({type(e).__name__}).") from None
        return {str(m.get("name") or m.get("model") or "") for m in ps.get("models", [])}

    def model_digest(self, model: str) -> str:
        """설치된 모델의 다이제스트 앞 12자 — 색인에 버전으로 기록."""
        req = urllib.request.Request(self.base_url + "/api/tags")
        try:
            with self._opener.open(req, timeout=30) as resp:
                tags = json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise ModelError(f"Ollama에 연결할 수 없습니다 ({type(e).__name__}).") from None
        want = model if ":" in model else f"{model}:latest"
        for m in tags.get("models", []):
            if m.get("name") == want or m.get("model") == want:
                return str(m.get("digest", ""))[:12]
        raise ModelError(f"Ollama에 모델 '{model}'이 없습니다 (ollama pull {model}).")


class OllamaEmbedder:
    def __init__(
        self,
        model: str,
        *,
        client: OllamaClient | None = None,
        query_prompt: str = "",
        document_prompt: str = "",
        dimensions: int | None = None,
        batch_size: int = 32,
    ) -> None:
        self.client = client or OllamaClient()
        self.model = model
        self.query_prompt = query_prompt
        self.document_prompt = document_prompt
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.model_id = f"ollama:{model}"
        self.version = self.client.model_digest(model)
        self.dim = int(self._embed(["dim"]).shape[1])
        # 검색 질문 한 줄은 CPU에서 (웹 서버가 켬). GPU에 올리면 답변 모델이 밀려나
        # 답변마다 다시 올리느라 8~9초가 더 걸린다. CPU는 첫 회 뒤 약 0.15초 (2026-11-30)
        self.query_on_cpu = False
        self.query_keep_alive: str | None = None  # 질문 임베딩 모델을 메모리에 둘 시간 (관리 화면)

    def _embed(self, inputs: list[str], *, cpu: bool = False, gpu: bool = False) -> np.ndarray:
        payload: dict[str, Any] = {"model": self.model, "input": inputs, "truncate": True}
        if self.dimensions:
            payload["dimensions"] = self.dimensions
        if gpu:  # 문서 임베딩: 웹 서버가 CPU에 올려 둔 것을 그대로 쓰면 수십 배 느리다
            payload["options"] = {"num_gpu": GPU_ALL_LAYERS}
        if cpu:
            payload["options"] = {"num_gpu": 0}
            if self.query_keep_alive:
                payload["keep_alive"] = _keep_alive_value(self.query_keep_alive)
        out = self.client.post("/api/embed", payload).get("embeddings")
        if not isinstance(out, list) or len(out) != len(inputs):
            raise ModelError("Ollama 임베딩 응답 형식이 올바르지 않습니다.")
        return l2_normalize(np.asarray(out, dtype=np.float32))

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        parts = [
            self._embed(
                [self.document_prompt + t for t in texts[i : i + self.batch_size]], gpu=True
            )
            for i in range(0, len(texts), self.batch_size)
        ]
        return np.vstack(parts)

    def warm_query(self) -> None:
        """질문 임베딩 모델을 미리 올려 둔다 (첫 검색이 기다리지 않게)."""
        self._embed(["준비"], cpu=self.query_on_cpu)

    def embed_query(self, text: str) -> np.ndarray:
        return self._embed([self.query_prompt + text], cpu=self.query_on_cpu)[0]


class OllamaChat:
    is_external = False

    def __init__(
        self,
        model: str,
        *,
        client: OllamaClient | None = None,
        temperature: float = 0.0,
        num_ctx: int = 16384,  # 근거 묶음이 기본 문맥 길이를 넘어 잘리지 않게
        think: bool = False,  # 생각 모드 모델도 바로 답하게 (근거 검증은 코드가 한다)
    ) -> None:
        self.client = client or OllamaClient()
        self.model = model
        self.model_id = f"ollama:{model}"
        self.temperature = temperature
        self.num_ctx = num_ctx
        self.think = think
        self.keep_alive: str | None = None  # 메모리에 둘 시간 (관리 화면, None이면 Ollama 기본 5분)

    def generate(
        self,
        messages: Sequence[dict[str, str]],
        *,
        images: Sequence[bytes] | None = None,
        schema: dict[str, Any] | None = None,
    ) -> ModelResult:
        msgs = [dict(m) for m in messages]
        if images:
            if not msgs:
                raise ValueError("이미지를 붙일 메시지가 없습니다.")
            msgs[-1]["images"] = [base64.b64encode(b).decode("ascii") for b in images]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": msgs,
            "stream": False,
            "think": self.think,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
            **self._keep(),
        }
        if schema is not None:
            payload["format"] = schema
        out = self.client.post("/api/chat", payload)
        text = (out.get("message") or {}).get("content")
        if not isinstance(text, str):
            raise ModelError("Ollama 생성 응답 형식이 올바르지 않습니다.")
        usage = {
            k: int(out[k])
            for k in ("prompt_eval_count", "eval_count")
            if isinstance(out.get(k), int)
        }
        return ModelResult(text=text, model=self.model_id, usage=usage)

    def generate_stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        schema: dict[str, Any] | None = None,
    ) -> Iterator[str]:
        """생성 글을 만들어지는 대로 조각씩 (웹 답변을 흘려 보이기). 설정은 generate와 같다."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [dict(m) for m in messages],
            "stream": True,
            "think": self.think,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
            **self._keep(),
        }
        if schema is not None:
            payload["format"] = schema
        for part in self.client.post_stream("/api/chat", payload):
            piece = (part.get("message") or {}).get("content")
            if isinstance(piece, str) and piece:
                yield piece

    def _keep(self) -> dict[str, Any]:
        return {"keep_alive": _keep_alive_value(self.keep_alive)} if self.keep_alive else {}

    def is_loaded(self) -> bool:
        want = self.model if ":" in self.model else f"{self.model}:latest"
        return want in self.client.loaded_models()

    def warm(self) -> None:
        """답변 모델을 미리 올려 둔다 — 답변 때와 같은 문맥 길이로 (다르면 다시 올린다)."""
        self.client.post(
            "/api/generate",
            {"model": self.model, "options": {"num_ctx": self.num_ctx}, **self._keep()},
        )


def _keep_alive_value(v: str) -> str | int:
    """'-1'(계속)은 숫자로 보내야 Ollama가 '내리지 않음'으로 읽는다."""
    return -1 if v == "-1" else v
