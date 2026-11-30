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
    # 절반 정밀도: GPU 메모리 약 절반. 웹 서버 둘이 각자 올려 GPU가 넘쳐 답변 모델이 4~5배
    # 느려진 일 (2026-11-30). torch에서 half로 내보내면 LayerNorm 형이 섞여 못 읽는다 →
    # FP32로 내보낸 뒤 onnxruntime의 float16 변환기(본체 .venv에 들어 있음, onnx만 필요)로 바꾼다
    ap.add_argument("--fp16-from", type=Path, help="이미 만든 FP32 폴더를 FP16으로 바꿔 --out에")
    args = ap.parse_args()
    if args.fp16_from:
        to_fp16(args.fp16_from, args.out)
        return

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


def to_fp16(src: Path, out: Path) -> None:
    import importlib.util
    import shutil

    import onnx

    # onnxruntime 패키지의 float16 변환기를 파일로 바로 읽는다 (이 가상환경엔 onnxruntime이 없다)
    f16 = (
        Path(__file__).resolve().parents[1]
        / ".venv/Lib/site-packages/onnxruntime/transformers/float16.py"
    )
    spec = importlib.util.spec_from_file_location("ort_float16", f16)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    m = onnx.load(str(src / "model.onnx"))  # 외부 가중치까지
    # 입력·출력은 그대로, 안쪽만 반정밀도. 2GB가 넘어 모양 추론(직렬화)은 끈다
    m16 = mod.convert_float_to_float16(m, keep_io_types=True, disable_shape_infer=True)
    out.mkdir(parents=True, exist_ok=True)
    onnx.save_model(m16, str(out / "model.onnx"), save_as_external_data=True,
                    all_tensors_to_one_file=True, location="model.onnx.data")  # fmt: skip
    shutil.copyfile(src / "tokenizer.json", out / "tokenizer.json")
    print("끝:", out)


if __name__ == "__main__":
    main()
