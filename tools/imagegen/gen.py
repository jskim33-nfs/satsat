"""장면 목록(JSON) → 사진 (FLUX.1-schnell, 로컬). 이미 있는 파일은 건너뛴다(이어서 하기).

장면 JSON: [{"id": "evt-cafe-01", "prompt": "...", "width": 1216, "height": 832, "seed": 1}, ...]
출력: <out>/<id>.jpg — 저장소 밖(합성 자료 폴더)에 둔다. 출력에는 개수·시간만.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

MODEL = "black-forest-labs/FLUX.1-schnell"


def main() -> None:
    ap = argparse.ArgumentParser(description="합성 사진 생성 (FLUX.1-schnell)")
    ap.add_argument("--scenes", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--steps", type=int, default=4)  # schnell은 1~4단계용
    ap.add_argument("--quality", type=int, default=88)
    args = ap.parse_args()

    import torch
    from diffusers import FluxPipeline

    scenes = json.loads(args.scenes.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    todo = [s for s in scenes if not (args.out / f"{s['id']}.jpg").exists()]
    print(f"장면 {len(scenes)}개 · 새로 만들 것 {len(todo)}개", flush=True)
    if not todo:
        return
    t0 = time.perf_counter()
    pipe = FluxPipeline.from_pretrained(MODEL, torch_dtype=torch.bfloat16)
    pipe.enable_model_cpu_offload()  # 변환기 24GB + T5 9.5GB → 32GB GPU에서 나눠 올림
    print(f"모델 준비 {time.perf_counter() - t0:.0f}초", flush=True)
    for i, s in enumerate(todo, 1):
        g = torch.Generator("cpu").manual_seed(int(s.get("seed", i)))
        img = pipe(
            s["prompt"],
            width=int(s.get("width", 1216)),
            height=int(s.get("height", 832)),
            num_inference_steps=args.steps,
            guidance_scale=0.0,
            max_sequence_length=256,
            generator=g,
        ).images[0]
        img.convert("RGB").save(args.out / f"{s['id']}.jpg", "JPEG", quality=args.quality)
        if i % 10 == 0 or i == len(todo):
            print(f"[{i}/{len(todo)}] 경과 {time.perf_counter() - t0:.0f}초", flush=True)


if __name__ == "__main__":
    main()
