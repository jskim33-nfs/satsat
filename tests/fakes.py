"""테스트용 가짜 모델·서버."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from satsat.models.base import l2_normalize

# 낱말 → 개념 축. 같은 축의 낱말은 서로 다른 표기여도 가까운 벡터가 된다.
CONCEPTS = {
    "자동차": 0, "차량": 0, "승용차": 0,
    "요리": 1, "조리": 1, "음식": 1,
    "계약": 2, "약정": 2,
}  # fmt: skip


class ConceptEmbedder:
    model_id = "fake:concept"
    dim = 8

    def __init__(self, version: str = "v1") -> None:
        self.version = version
        self.calls = 0

    def _vec(self, text: str) -> np.ndarray:
        v = np.full(self.dim, 0.01, dtype=np.float32)
        for word, axis in CONCEPTS.items():
            v[axis] += text.count(word)
        return v

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        self.calls += 1
        return l2_normalize(np.array([self._vec(t) for t in texts]).reshape(len(texts), self.dim))

    def embed_query(self, text: str) -> np.ndarray:
        return l2_normalize(self._vec(text))


class FakeOllama:
    """/api/tags · /api/embed · /api/chat 를 흉내 내는 로컬 서버. 받은 요청을 기록한다."""

    def __init__(self, models: tuple[str, ...] = ("bge-m3:latest",)) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.fail_with: int | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                pass

            def _send(self, code: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/api/tags":
                    self._send(
                        200,
                        {"models": [{"name": m, "model": m, "digest": "0123456789abcdef"}
                                    for m in models]},
                    )  # fmt: skip
                else:
                    self._send(404, {})

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, body))
                if outer.fail_with:
                    self._send(outer.fail_with, {"error": "실패: " + json.dumps(body)})
                elif self.path == "/api/embed":
                    vecs = [[float(len(t)), 1.0, 0.0] for t in body["input"]]
                    self._send(200, {"embeddings": vecs})
                elif self.path == "/api/chat":
                    self._send(
                        200,
                        {"message": {"content": "답변"}, "prompt_eval_count": 5, "eval_count": 2},
                    )
                else:
                    self._send(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> FakeOllama:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
