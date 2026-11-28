"""재정렬 어댑터: bge-reranker-v2-m3 (BAAI, Apache-2.0) ONNX.
onnxruntime(DirectML GPU) + tokenizers. D-35 실험.
모델 파일은 scripts/export_bge_reranker.py로 만든 저장소 밖 폴더(model.onnx·tokenizer.json).
이 PC 안에서만 계산한다 (네트워크 없음). 오류 메시지에 질의·문서 원문을 넣지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

from satsat.models.base import ModelError

DEFAULT_DIR = Path(r"E:\models\bge-reranker-v2-m3-onnx")
MAX_TOKENS = 512
BATCH = 16


class OnnxReranker:
    def __init__(self, model_dir: Path = DEFAULT_DIR) -> None:
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as e:
            raise ModelError("onnxruntime·tokenizers가 설치되어 있지 않습니다.") from e
        if not (model_dir / "model.onnx").exists():
            raise ModelError("bge 재정렬 모델 파일이 없습니다 (scripts/export_bge_reranker.py).")
        self.tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding(pad_id=self.tok.token_to_id("<pad>") or 1)
        providers = [p for p in ("DmlExecutionProvider", "CPUExecutionProvider")
                     if p in ort.get_available_providers()]  # fmt: skip
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(
            str(model_dir / "model.onnx"), opts, providers=providers
        )
        self.model_id = "onnx:bge-reranker-v2-m3"

    def score(self, query: str, docs: Sequence[str]) -> list[float]:
        out: list[float] = []
        for i in range(0, len(docs), BATCH):
            enc = self.tok.encode_batch([(query, d) for d in docs[i : i + BATCH]])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            logits = self.session.run(["logits"], {"input_ids": ids, "attention_mask": mask})[0]
            out.extend((1.0 / (1.0 + np.exp(-logits[:, 0]))).tolist())
        return out
