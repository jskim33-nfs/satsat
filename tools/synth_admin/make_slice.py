"""시험판 합성 자료 만들기: 사진 → 본문 → 파일 → 평가 질문.

  .venv\\Scripts\\python -m tools.synth_admin.make_slice [--root E:\\satsat-admin-samples\\합성]

출력은 저장소 밖. 이미 만든 사진·본문(캐시)·파일은 다시 만들지 않는다.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from .builders import Hangul, doc_html, phone_photo, scan_pdf, write_pptx, write_xlsx
from .writer import Writer

REPO = Path(__file__).resolve().parents[2]
IMAGEGEN = REPO / "tools" / "imagegen"


def make_photos(work: Path, requests: list[dict]) -> Path:
    photos = work / "photos"
    scenes = work / "scenes.json"
    scenes.parent.mkdir(parents=True, exist_ok=True)
    scenes.write_text(json.dumps(requests, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ, HF_HUB_CACHE=r"E:\models\huggingface\hub", HF_HUB_OFFLINE="1",
               PYTHONIOENCODING="utf-8")  # fmt: skip
    env.pop("HF_HOME", None)
    subprocess.run([str(IMAGEGEN / ".venv" / "Scripts" / "python.exe"), str(IMAGEGEN / "gen.py"),
                    "--scenes", str(scenes), "--out", str(photos)], check=True, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    return photos


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(r"E:\satsat-admin-samples\합성"))
    ap.add_argument("--work", type=Path, default=Path(r"E:\satsat-admin-samples\_work\slice"))
    ap.add_argument(
        "--questions",
        type=Path,
        default=REPO / "domains" / "disaster-admin" / "eval" / "questions.jsonl",
    )
    ap.add_argument("--plan", default="slice", choices=["slice", "full"])
    ap.add_argument("--only", help="이 묶음(group)만 만든다 (쉼표 목록)")
    ap.add_argument("--questions-only", action="store_true")
    args = ap.parse_args()
    plan = importlib.import_module(f".plan_{args.plan}", __package__)

    docs = plan.specs()
    if not args.questions_only:
        print("1) 사진", flush=True)
        photos = make_photos(args.work, plan.scene_requests())
        writer = Writer(args.work / "text_cache.json")
        groups = list(dict.fromkeys(d.get("group", "all") for d in docs))
        if args.only:
            groups = [g for g in groups if g in args.only.split(",")]
        for n, g in enumerate(groups, 1):
            part = [d for d in docs if d.get("group", "all") == g]
            build_group(part, docs, writer, photos, args)
            print(f"묶음 끝 [{n}/{len(groups)}] {g} · 문서 {len(part)}건", flush=True)

    print("4) 평가 질문", flush=True)
    args.questions.parent.mkdir(parents=True, exist_ok=True)
    qs = plan.questions(str(args.root))
    args.questions.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in qs) + "\n",
                              encoding="utf-8")  # fmt: skip
    print(f"끝: 문서 {len(docs)}건 · 질문 {len(qs)}개 → {args.root}", flush=True)


def build_group(docs: list[dict], all_docs: list[dict], writer: Writer, photos: Path,
                args: argparse.Namespace) -> None:  # fmt: skip
    """묶음 하나: 본문(gemma) → 한글 문서 → 엑셀·PPT·사진·휴대폰 사진."""
    by_id = {d["id"]: d for d in all_docs}
    bodies: dict[str, list[tuple[str, list[str]]]] = {}
    for d in docs:
        if "sections" not in d or (args.root / d["path"]).exists():
            continue
        secs = []
        for heading, facts, n in d["sections"]:
            must = d.get("must", {}).get(heading)
            secs.append((heading, writer.section(d["fmt"], d["title"], heading, facts, n, must)))
        bodies[d["id"]] = secs
        print(f"  본문 {d['id']}", flush=True)

    html_dir = args.work / "html"
    html_dir.mkdir(parents=True, exist_ok=True)
    with Hangul() as hg:
        for d in docs:
            if d["id"] not in bodies:
                continue
            out = args.root / d["path"]
            if out.exists():
                continue
            hp = html_dir / f"{d['id']}.html"
            hp.write_text(doc_html(d, bodies[d["id"]], photos), encoding="cp949",
                          errors="xmlcharrefreplace")  # fmt: skip
            pdf_copy = args.work / "pdf" / f"{d['id']}.pdf"  # 스캔·휴대폰 사진용
            if d["fmt"] == "scan":
                hg.html_to(hp, {"PDF": pdf_copy})
                scan_pdf(pdf_copy, out, seed=len(d["id"]))
            elif d["fmt"] == "pdf":  # 같은 키 "PDF"를 두 번 쓰면 사본만 남는다
                hg.html_to(hp, {"PDF": pdf_copy})
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(pdf_copy, out)
            else:
                hg.html_to(hp, {d["fmt"].upper(): out, "PDF": pdf_copy})
            print(f"  {d['fmt']:5} {d['path']}", flush=True)
    for d in sorted(docs, key=lambda x: x["fmt"] == "phone"):  # 휴대폰 사진은 원본 PDF 뒤에
        out = args.root / d["path"]
        if out.exists():
            continue
        if d["fmt"] == "xlsx":
            write_xlsx(out, d["sheets"])
        elif d["fmt"] == "pptx":
            write_pptx(out, d["slides"], photos, d.get("meta"))
        elif d["fmt"] == "jpg":
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(photos / f"{d['scene_id']}.jpg", out)
        elif d["fmt"] == "phone":
            phone_photo(args.work / "pdf" / f"{by_id[d['of']]['id']}.pdf", out, seed=7)
        else:
            continue
        print(f"  {d['fmt']:5} {d['path']}", flush=True)


if __name__ == "__main__":
    main()
