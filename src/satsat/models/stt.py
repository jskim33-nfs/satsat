"""음성 → 글 (검색창 마이크). 이 PC에서만 — 음성을 외부 서비스로 보내지 않는다 (SECURITY 4절).

Whisper large-v3-turbo(CTranslate2 변환, MIT)를 faster-whisper로 돌린다 (D-39).
- 음성은 메모리에서만 다룬다: 디스크에 쓰지 않고, 로그에 남기지 않는다.
- GPU(CUDA)가 되면 GPU(질문 하나 약 0.1초), 안 되면 CPU(약 3~4초). Whisper는 짧은 말도 30초로
  채워 처리해 CPU에서는 길이와 상관없이 느리다.
- GPU 메모리가 빠듯하다(답변 모델 gemma 31b가 대부분) → 마이크를 처음 쓸 때 올리고, 한동안
  안 쓰면 내린다. 같이 올려도 답변 모델은 GPU에 그대로 남는 것을 확인함 (2026-11-30).
- 분야 용어(도메인 팩 용어 사전)를 hotwords로 준다: 전문용어를 비슷한 소리의
  엉뚱한 말로 적는 일이 줄어든다.
"""

from __future__ import annotations

import io
import os
import threading
import time
from pathlib import Path
from typing import Any

from satsat.models.base import ModelError

DEFAULT_WHISPER_DIR = Path(
    os.environ.get("SATSAT_STT_MODEL_DIR", r"E:\models\faster-whisper-large-v3-turbo")
)
IDLE_UNLOAD_SECONDS = 600  # 이만큼 안 쓰면 모델을 내린다 (GPU 메모리 돌려주기)
MAX_AUDIO_SECONDS = 30.0  # 검색어 한 마디면 충분 — 긴 녹음은 자른다
CPU_THREADS = 16  # 24코어 PC에서 측정: 기본값보다 약 25% 빠름


def _add_cuda_dirs() -> None:
    """pip의 nvidia-* 패키지(cuBLAS·cuDNN)나 SATSAT_CUDA_DLL_DIR의 DLL을 찾게 한다 (Windows)."""
    if os.name != "nt":
        return
    dirs = [d for d in os.environ.get("SATSAT_CUDA_DLL_DIR", "").split(os.pathsep) if d]
    try:
        import nvidia  # type: ignore[import-not-found]  # nvidia-cublas-cu12 등 (선택)

        for root in getattr(nvidia, "__path__", []):
            dirs += [str(p) for p in Path(root).glob("*/bin")]
    except ImportError:
        pass
    for d in dirs:
        if Path(d).is_dir():
            os.add_dll_directory(d)
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


class WhisperSTT:
    model_id = "whisper-large-v3-turbo"

    def __init__(
        self,
        model_dir: Path = DEFAULT_WHISPER_DIR,
        *,
        device: str = "auto",
        hotwords: str = "",
        idle_unload_seconds: float = IDLE_UNLOAD_SECONDS,
    ) -> None:
        if not (Path(model_dir) / "model.bin").is_file():
            raise ModelError("음성 인식 모델 파일이 없습니다.")
        try:
            import faster_whisper  # noqa: F401
        except ImportError as e:
            raise ModelError("faster-whisper가 설치되어 있지 않습니다.") from e
        self.model_dir = Path(model_dir)
        self.device = device
        self.hotwords = hotwords
        self.idle_unload_seconds = idle_unload_seconds
        self.used_device = ""  # 실제로 쓴 장치 (cuda/cpu) — 화면·측정용
        self._model: Any = None
        self._lock = threading.Lock()
        self._last_used = 0.0
        self._watcher: threading.Thread | None = None

    # ── 적재·내리기 ──

    def _load(self) -> None:
        from faster_whisper import WhisperModel

        if self.device in ("auto", "cuda"):
            _add_cuda_dirs()
            try:
                import ctranslate2

                if ctranslate2.get_cuda_device_count() > 0:
                    model = WhisperModel(
                        str(self.model_dir), device="cuda", compute_type="int8_float16"
                    )
                    self._warm(model)  # CUDA 라이브러리가 없으면 여기서 실패한다
                    self._model, self.used_device = model, "cuda"
                    return
            except (RuntimeError, OSError, ValueError):
                if self.device == "cuda":
                    raise ModelError("GPU 음성 인식을 시작할 수 없습니다.") from None
        model = WhisperModel(
            str(self.model_dir), device="cpu", compute_type="int8", cpu_threads=CPU_THREADS
        )
        self._model, self.used_device = model, "cpu"

    @staticmethod
    def _warm(model: Any) -> None:
        import numpy as np

        segs, _ = model.transcribe(np.zeros(16000, dtype=np.float32), language="ko", beam_size=1)
        list(segs)

    def _watch_idle(self) -> None:
        while True:
            idle = self.idle_unload_seconds  # 관리 화면에서 바뀔 수 있다 (0이면 내리지 않음)
            time.sleep(60.0 if idle <= 0 else min(60.0, idle / 2))
            with self._lock:
                if self._model is None:
                    self._watcher = None
                    return
                idle = self.idle_unload_seconds
                if idle > 0 and time.monotonic() - self._last_used > idle:
                    self._model = None  # 메모리(GPU 포함) 돌려주기
                    self.used_device = ""
                    self._watcher = None
                    return

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self.used_device = ""

    @property
    def loaded(self) -> bool:
        return self._model is not None

    # ── 인식 ──

    def transcribe(self, audio: bytes, *, language: str = "ko") -> str:
        """녹음 파일(webm/ogg/mp4/wav …) → 글. 음성은 메모리에서만."""
        if not audio:
            return ""
        from faster_whisper import decode_audio

        try:
            samples = decode_audio(io.BytesIO(audio), sampling_rate=16000)
        except Exception as e:  # noqa: BLE001 — 형식이 이상한 녹음
            raise ModelError("녹음을 읽을 수 없습니다.") from e
        samples = samples[: int(MAX_AUDIO_SECONDS * 16000)]
        with self._lock:
            if self._model is None:
                self._load()
            self._last_used = time.monotonic()
            if self._watcher is None:
                self._watcher = threading.Thread(target=self._watch_idle, daemon=True)
                self._watcher.start()
            segs, _ = self._model.transcribe(
                samples,
                language=language,
                beam_size=1,
                condition_on_previous_text=False,
                vad_filter=True,  # 앞뒤 조용한 부분은 버린다
                hotwords=self.hotwords or None,
            )
            text = "".join(s.text for s in segs).strip()
            self._last_used = time.monotonic()
        return text.rstrip(".。")  # 검색어 끝의 마침표는 빼기
