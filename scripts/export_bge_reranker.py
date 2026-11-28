"""bge-reranker-v2-m3(BAAI 공식, Apache-2.0) → ONNX 변환 (D-35). 샅샅 본체 대신 torch가 있는
이미지 생성 가상환경에서 한 번 실행한다. 결과는 저장소 밖 모델 폴더.

  set HF_HUB_CACHE=E:\\models\\huggingface\\hub
  tools\\imagegen\\.venv\\Scripts\\python scripts\\export_bge_reranker.py [--out E:\\models\\bge-reranker-v2-m3-onnx]

출력: model.onnx(+외부 가중치) · tokenizer.json. 샅샅은 onnxruntime(DirectML)·tokenizers로만 읽는다.
"""

from __future__ import annotations

import argparse
from pathlib import Path

MODEL = "BAAI/bge-reranker-v2-m3"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(r"E:\models\bge-reranker-v2-m3-onnx"))
    args = ap.parse_args()

    import shutil
    import tempfile

    import onnx
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(MODEL)
    model = AutoModelForSequenceClassification.from_pretrained(MODEL).eval()
    args.out.mkdir(parents=True, exist_ok=True)
    tok.backend_tokenizer.save(str(args.out / "tokenizer.json"))
    enc = tok(["질의"], ["문서 내용"], return_tensors="pt", padding=True)
    tmp = Path(tempfile.mkdtemp(dir=args.out))  # 내보내기는 가중치를 여러 파일로 흩는다 → 합친다
    with torch.no_grad():
        torch.onnx.export(
            model,
            (enc["input_ids"], enc["attention_mask"]),
            str(tmp / "model.onnx"),
            input_names=["input_ids", "attention_mask"],
            output_names=["logits"],
            dynamic_axes={
                "input_ids": {0: "batch", 1: "seq"},
                "attention_mask": {0: "batch", 1: "seq"},
                "logits": {0: "batch"},
            },  # fmt: skip
            opset_version=17,
            dynamo=False,
        )
    m = onnx.load(str(tmp / "model.onnx"))
    onnx.save_model(m, str(args.out / "model.onnx"), save_as_external_data=True,
                    all_tensors_to_one_file=True, location="model.onnx.data")  # fmt: skip
    shutil.rmtree(tmp)
    print("끝:", args.out)


if __name__ == "__main__":
    main()
