"""OCR 후보 비교: 글자 레이어가 정확한 실제 페이지를 이미지로만 렌더링해 OCR → PDF 텍스트와 CER.

  .venv\\Scripts\\python eval/ocr_compare.py --data-dir E:\\satsat-data --pages 40 \\
      --engines windows-ocr ollama:gemma3:4b ollama:qwen3-vl:8b

- 정답지를 사람이 만들 필요가 없고, 기관 문서의 실제 글꼴·배치를 그대로 쓴다.
- 표본: 형식별로 고르게, 글자 100~2,000자, 깨짐 없는 쪽. 고정 시드.
- 화면·결과에는 숫자와 문서 ID 앞 12자·쪽 번호만 (원문 없음). 결과는 eval/results/ (git 제외).
"""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import statistics
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

import pypdfium2 as pdfium

from satsat.cli import open_storage
from satsat.config import load_settings
from satsat.extract.ocr import (
    OCR_RENDER_DPI,
    OcrEngine,
    VlmOcr,
    WindowsOcr,
    cer,
    char_bag_f1,
    insertion_ratio,
    token_recall,
)
from satsat.index import KoreanTokenizer

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def sample_pages(conn, n: int, seed: int) -> list[tuple[str, int, str, str]]:
    """(sha, page_no, format, 정답 텍스트) 형식별 고르게."""
    rows = conn.execute(
        "SELECT p.sha256, p.page_no, f.format, p.text FROM page_texts p "
        "JOIN (SELECT sha256, MIN(format) AS format FROM files WHERE status='done' "
        "      GROUP BY sha256) f ON f.sha256 = p.sha256 "
        "WHERE p.needs_ocr = 0 AND p.chars BETWEEN 100 AND 2000 AND p.flags NOT LIKE '%garbled%'"
    ).fetchall()
    by_fmt: dict[str, list] = defaultdict(list)
    for r in rows:
        by_fmt[r[2]].append(r)
    rng = random.Random(seed)
    for v in by_fmt.values():
        rng.shuffle(v)
    picked: list = []
    while len(picked) < n and any(by_fmt.values()):
        for fmt in sorted(by_fmt):
            if by_fmt[fmt] and len(picked) < n:
                picked.append(by_fmt[fmt].pop())
    return picked


def render_png(storage, conn, sha: str, page_no: int) -> bytes:
    pdf_id = conn.execute("SELECT pdf_id FROM renditions WHERE sha256=?", (sha,)).fetchone()[0]
    pdf = pdfium.PdfDocument(storage.blobs.get(pdf_id))
    try:
        page = pdf[page_no - 1]
        img = page.render(scale=OCR_RENDER_DPI / 72, fill_color=(255, 255, 255, 255)).to_pil()
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        return buf.getvalue()
    finally:
        pdf.close()


def make_engine(name: str, storage) -> OcrEngine:
    if name == "windows-ocr":
        return WindowsOcr(storage)
    if name.startswith("ollama:"):
        return VlmOcr(name.removeprefix("ollama:"))
    raise SystemExit(f"알 수 없는 엔진: {name}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--pages", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--engines", nargs="+", default=["windows-ocr"])
    args = ap.parse_args()
    env = dict(os.environ)
    if args.data_dir:
        env["SATSAT_DATA_DIR"] = str(args.data_dir)
    settings = load_settings(env)
    storage = open_storage(settings)
    conn = storage.connect()

    pages = sample_pages(conn, args.pages, args.seed)
    fmts = defaultdict(int)
    for p in pages:
        fmts[p[2]] += 1
    print(f"표본 {len(pages)}쪽: " + " · ".join(f"{k} {v}" for k, v in sorted(fmts.items())))
    t = time.perf_counter()
    images = [render_png(storage, conn, sha, no) for sha, no, _, _ in pages]
    print(f"렌더링 {time.perf_counter() - t:.1f}초 ({OCR_RENDER_DPI} DPI, 메모리에서만)")

    tok = KoreanTokenizer()
    ref_tokens = [set(tok.tokenize(ref)) for _, _, _, ref in pages]
    report: dict = {"date": date.today().isoformat(), "dpi": OCR_RENDER_DPI, "engines": {}}
    for name in args.engines:
        engine = make_engine(name, storage)
        t = time.perf_counter()
        results = engine.recognize(images)
        secs = time.perf_counter() - t
        rows = []
        for (sha, no, fmt, ref), res, rt in zip(pages, results, ref_tokens, strict=True):
            rows.append(
                {
                    "doc": sha[:12], "page": no, "format": fmt,
                    "cer": round(cer(ref, res.text), 4),
                    "bag_f1": round(char_bag_f1(ref, res.text), 4),
                    "tok_recall": round(token_recall(rt, set(tok.tokenize(res.text))), 4),
                    "insert": round(insertion_ratio(ref, res.text), 4),
                    "conf": None if res.confidence is None else round(res.confidence, 4),
                }
            )  # fmt: skip
        cers = [r["cer"] for r in rows]
        recalls = [r["tok_recall"] for r in rows]
        by_fmt = defaultdict(list)
        for r in rows:
            by_fmt[r["format"]].append(r["tok_recall"])
        summary = {
            "tok_recall_median": statistics.median(recalls),
            "tok_recall_mean": statistics.fmean(recalls),
            "bag_f1_median": statistics.median(r["bag_f1"] for r in rows),
            "cer_median": statistics.median(cers),
            "cer_mean": statistics.fmean(cers),
            "pages_cer_over_10pct": sum(c > 0.10 for c in cers),
            "insert_over_10pct": sum(r["insert"] > 0.10 for r in rows),
            "sec_per_page": secs / len(rows),
            "tok_recall_by_format_median": {
                k: statistics.median(v) for k, v in sorted(by_fmt.items())
            },
        }
        confs = [(r["conf"], r["tok_recall"]) for r in rows if r["conf"] is not None]
        if len(confs) >= 5 and len({c for c, _ in confs}) > 1:
            summary["conf_recall_corr"] = statistics.correlation(
                [c for c, _ in confs], [e for _, e in confs]
            )
        report["engines"][name] = {"summary": summary, "pages": rows}
        fm = " · ".join(
            f"{k} {v * 100:.0f}%" for k, v in summary["tok_recall_by_format_median"].items()
        )
        corr = summary.get("conf_recall_corr")
        print(
            f"[{name}] 검색어 재현율 중앙값 {summary['tok_recall_median'] * 100:.1f}% "
            f"평균 {summary['tok_recall_mean'] * 100:.1f}% · 글자 일치 F1 "
            f"{summary['bag_f1_median'] * 100:.1f}% · CER {summary['cer_median'] * 100:.1f}%\n"
            f"    CER 10% 넘는 쪽 {summary['pages_cer_over_10pct']} · 지어낸 의심 "
            f"{summary['insert_over_10pct']} · 쪽당 {summary['sec_per_page']:.1f}초"
            + (f" · 신뢰도-재현율 상관 {corr:.2f}" if corr is not None else "")
            + f"\n    형식별 검색어 재현율 {fm}"
        )
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{date.today().isoformat()}_ocr_compare.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: eval/results/{out.name}")
    conn.close()


if __name__ == "__main__":
    main()
