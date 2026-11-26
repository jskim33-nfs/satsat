"""OCR 엔진 어댑터와 채점 (후보 비교 → 채택은 D-기록 후).

- OcrEngine: 페이지 이미지(PNG 바이트) 여러 장 → 쪽마다 (텍스트, 신뢰도 또는 None).
- WindowsOcr: Windows 내장 OCR(PowerShell). 이미지는 암호화 작업 폴더에 잠깐 쓰고 바로 지운다.
- VlmOcr: Ollama 비전 모델. "보이는 글자만 옮겨 적기"를 지시하고 온도 0.
  신뢰도는 토큰 확률 평균(Ollama가 logprobs를 주면), 아니면 None.
- cer(): 공백 무시 문자 오류율 (NFKC 정규화).
"""

from __future__ import annotations

import io
import json
import math
import subprocess
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image

from satsat.models.ollama import OllamaClient
from satsat.store.storage import Storage

WINOCR_SCRIPT = Path(__file__).with_name("winocr.ps1")
OCR_RENDER_DPI = 200
DEFAULT_OCR_MODEL = "gemma4:31b"  # D-20: 후보 비교에서 검색어 재현율 최고

VLM_PROMPT = (
    "이 이미지는 문서의 한 쪽입니다. "
    "이미지에 보이는 글자를 빠짐없이, 보이는 그대로 옮겨 적으세요.\n"
    "- 위에서 아래, 왼쪽에서 오른쪽 순서로 줄마다 적습니다.\n"
    "- 설명·요약·번역·추측을 덧붙이지 않습니다. 읽을 수 없는 글자는 적지 않습니다.\n"
    "- 글자가 없으면 아무것도 출력하지 않습니다."
)


class OcrError(RuntimeError):
    pass


@dataclass(frozen=True)
class OcrPage:
    text: str
    confidence: float | None  # 0~1, 엔진이 주지 않으면 None


class OcrEngine(Protocol):
    name: str

    def recognize(self, images: Sequence[bytes]) -> list[OcrPage]: ...


def _png(data: bytes) -> bytes:
    """어떤 형식이든 PNG로 (Windows OCR 디코더·VLM 공통)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    buf = io.BytesIO()
    Image.open(io.BytesIO(data)).convert("RGB").save(buf, "PNG")
    return buf.getvalue()


class WindowsOcr:
    name = "windows-ocr"

    def __init__(self, storage: Storage, lang: str = "ko", timeout: float = 600) -> None:
        self.storage = storage
        self.lang = lang
        self.timeout = timeout

    def recognize(self, images: Sequence[bytes]) -> list[OcrPage]:
        if not images:
            return []
        with self.storage.workdir("ocr") as wd:
            for i, data in enumerate(images):
                (wd / f"{i:05d}.png").write_bytes(_png(data))
            proc = subprocess.run(
                [
                    "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", str(WINOCR_SCRIPT), "-Dir", str(wd), "-Lang", self.lang,
                ],
                capture_output=True,
                timeout=self.timeout,
            )  # fmt: skip
        results: dict[int, OcrPage] = {}
        for line in proc.stdout.decode("utf-8", "replace").splitlines():
            line = line.strip().lstrip("﻿")
            if not line.startswith("{"):
                continue
            obj = json.loads(line)
            if obj.get("error") == "ocr_language_missing":
                raise OcrError("Windows OCR 한국어 언어 팩이 없습니다.")
            name = obj.get("file", "")
            if not name.endswith(".png"):
                continue
            lines = obj.get("lines") or []
            if isinstance(lines, str):  # PowerShell이 한 줄짜리 배열을 문자열로 줄 때
                lines = [lines]
            results[int(name[:-4])] = OcrPage("\n".join(lines), None)
        if proc.returncode not in (0,) and not results:
            raise OcrError(f"Windows OCR 실행 실패 (종료 코드 {proc.returncode}).")
        return [results.get(i, OcrPage("", None)) for i in range(len(images))]


class VlmOcr:
    """Ollama 비전 모델 OCR. 근거 자료용이므로 '지어내기' 위험을 평가에서 따로 본다."""

    def __init__(
        self, model: str, client: OllamaClient | None = None, max_tokens: int = 16384
    ) -> None:
        self.model = model
        self.name = f"ollama:{model}"
        self.client = client or OllamaClient(timeout=900)
        self.max_tokens = max_tokens

    def recognize(self, images: Sequence[bytes]) -> list[OcrPage]:
        import base64

        out: list[OcrPage] = []
        for data in images:
            payload = {
                "model": self.model,
                "messages": [
                    {
                        "role": "user",
                        "content": VLM_PROMPT,
                        "images": [base64.b64encode(_png(data)).decode("ascii")],
                    }
                ],
                "stream": False,
                "think": False,
                "logprobs": True,
                "options": {"temperature": 0, "num_predict": self.max_tokens},
            }
            res = self.client.post("/api/chat", payload)
            text = ((res.get("message") or {}).get("content") or "").strip()
            out.append(OcrPage(text, _mean_prob(res.get("logprobs"))))
        return out


def _mean_prob(logprobs: object) -> float | None:
    if not isinstance(logprobs, list) or not logprobs:
        return None
    vals = [lp.get("logprob") for lp in logprobs if isinstance(lp, dict)]
    vals = [v for v in vals if isinstance(v, int | float)]
    if not vals:
        return None
    return math.exp(sum(vals) / len(vals))


# ───────── 채점 ─────────


def normalize_for_cer(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).split())


def edit_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(reference: str, hypothesis: str) -> float:
    """문자 오류율 = 편집 거리 / 정답 길이 (공백 무시). 정답이 비면 0 또는 1."""
    ref, hyp = normalize_for_cer(reference), normalize_for_cer(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


def char_bag_f1(reference: str, hypothesis: str) -> float:
    """순서를 무시한 글자 일치 F1 — 읽는 순서(표·다단) 차이에 덜 민감하다."""
    from collections import Counter

    ref, hyp = Counter(normalize_for_cer(reference)), Counter(normalize_for_cer(hypothesis))
    overlap = sum((ref & hyp).values())
    if not overlap:
        return 0.0
    p, r = overlap / sum(hyp.values()), overlap / sum(ref.values())
    return 2 * p * r / (p + r)


def token_recall(ref_tokens: set[str], hyp_tokens: set[str]) -> float:
    """정답 쪽 검색 토큰 중 OCR 결과에도 나온 비율 — 검색 가능성에 가장 가까운 지표."""
    return len(ref_tokens & hyp_tokens) / len(ref_tokens) if ref_tokens else 1.0


def insertion_ratio(reference: str, hypothesis: str) -> float:
    """정답보다 길게 나온 비율 — 없는 글자를 지어낸 정도의 대략적 지표."""
    ref, hyp = normalize_for_cer(reference), normalize_for_cer(hypothesis)
    return max(0, len(hyp) - len(ref)) / max(len(ref), 1)
