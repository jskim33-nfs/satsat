"""기준선: 기존 검색기(후기판 기본 검색 `retrieve_lexical`) 평가 (PRD 완료 기준 5).

  .venv\\Scripts\\python eval/baseline_legacy.py --legacy-dir "<후기판 폴더>"
      --source E:\\satsat-samples --pack fire-investigation
      --compare eval/results/<날짜>_default_<임베딩>.json

- 기존 검색기는 자기 가상환경(<후기판>/.venv)으로 실행한다. 모델 호출 없음.
- 기존 검색기가 만드는 평문 SQLite 색인은 샅샅의 암호화 작업 폴더(EFS) 안에만 만들고 끝나면 지운다.
  기존 검색기 폴더에는 쓰지 않는다(바이트코드 캐시 끔, 설정 폴더도 작업 폴더로).
- 기존 검색기는 HWP/HWPX만 색인하고 쪽 번호가 없다 → 문서 지표만. HWP 정답 문항끼리 따로 비교.
- 화면·결과 파일에는 문항 id와 숫자만 (질문 원문·경로 없음).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from satsat.cli import open_storage
from satsat.config import load_settings
from satsat.domain import load_pack
from satsat.evaluation import load_questions, resolve_paths
from satsat.evaluation.metrics import score_question, summarize
from satsat.evaluation.runner import _norm_path

RESULTS_DIR = Path(__file__).resolve().parent / "results"
HWP_SUFFIXES = (".hwp", ".hwpx")

# 기존 검색기 쪽에서 도는 코드 (기존 검색기 가상환경). 결과는 문항 id → 순위 경로 목록.
_RUNNER = r"""
import json, sys
from pathlib import Path
legacy, source, db, questions, out = sys.argv[1:6]
sys.path.insert(0, legacy)
from sop_index import build
from sop_lexical import retrieve_lexical
build(source, db)
results, errors = {}, {}
for line in Path(questions).read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    q = json.loads(line)
    try:
        sources, _ = retrieve_lexical(Path(db), q["question"])
        results[q["id"]] = [s["path"] for s in sources]
    except ValueError as e:  # 검색어 12개 초과 등 — 기존 검색기의 실제 동작이므로 0건으로
        results[q["id"]] = []
        errors[q["id"]] = type(e).__name__
Path(out).write_text(json.dumps({"results": results, "errors": errors}, ensure_ascii=False),
                     encoding="utf-8")
print("기존 검색기 색인·검색 완료", len(results), "문항")
"""


def _is_hwp(doc: str) -> bool:
    return _norm_path(doc).endswith(HWP_SUFFIXES)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="기존 검색기 기준선 평가")
    ap.add_argument("--legacy-dir", type=Path, required=True, help="후기판 폴더 (.venv 포함)")
    ap.add_argument("--source", type=Path, required=True, help="원본 폴더 (HWP/HWPX를 색인)")
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--pack", help="도메인 팩 (기본: SATSAT_DOMAIN_PACK)")
    ap.add_argument("--compare", type=Path, help="신규 시스템 결과 JSON (문항별 승패 비교)")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args(argv)

    code_dir = args.legacy_dir / "SOP 검색 시스템"
    py = args.legacy_dir / ".venv" / "Scripts" / "python.exe"
    if not (code_dir / "sop_lexical.py").exists() or not py.exists():
        sys.exit("후기판 폴더에 'SOP 검색 시스템/sop_lexical.py'와 '.venv'가 있어야 합니다.")

    env = dict(os.environ)
    if args.data_dir:
        env["SATSAT_DATA_DIR"] = str(args.data_dir)
    if args.pack:
        env["SATSAT_DOMAIN_PACK"] = args.pack
    settings = load_settings(env)
    pack = load_pack(settings.domains_dir, settings.domain_pack)
    if pack.eval_path is None or not pack.eval_path.exists():
        sys.exit("평가셋이 없습니다.")
    questions = [q for q in load_questions(pack.eval_path) if q.answers]

    st = open_storage(settings)
    with st.workdir("baseline") as wd:
        runner = wd / "runner.py"
        runner.write_text(_RUNNER, encoding="utf-8")
        out = wd / "out.json"
        child_env = {
            k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV"))
        }
        child_env |= {
            "PYTHONDONTWRITEBYTECODE": "1",  # 기존 검색기 폴더에 __pycache__를 만들지 않음
            "PYTHONUTF8": "1",
            "SOP_DATA_DIR": str(wd / "sopdata"),  # 기존 검색기 설정·백업도 작업 폴더 안에
        }
        cmd = [str(py), "-B", str(runner), str(code_dir), str(args.source), str(wd / "legacy.db"),
               str(pack.eval_path), str(out)]  # fmt: skip
        proc = subprocess.run(cmd, env=child_env, cwd=wd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")  # fmt: skip
        if proc.returncode != 0:
            # 기존 검색기 오류 메시지에 경로가 들어갈 수 있으나 화면에만 (로그 파일 아님)
            sys.exit(f"기존 검색기 실행 실패 (코드 {proc.returncode})\n{proc.stderr[-2000:]}")
        print(proc.stdout.strip().splitlines()[-1])
        raw = json.loads(out.read_text(encoding="utf-8"))

    conn = st.connect()
    resolved = resolve_paths(
        conn, {a.doc for q in questions for a in q.answers} | {p for v in raw["results"].values()
                                                               for p in v}
    )  # fmt: skip
    scores = []
    for q in questions:
        answer_docs = {
            resolved.docs[k] for a in q.answers if (k := _norm_path(a.doc)) in resolved.docs
        }
        if not answer_docs:
            continue
        ranked = [
            resolved.docs.get(_norm_path(p), f"?{i}") for i, p in enumerate(raw["results"][q.id])
        ]
        group = "hwp" if any(_is_hwp(a.doc) for a in q.answers) else "기타형식"
        scores.append(score_question(q.id, group, [(d, 0) for d in ranked], answer_docs, set()))
    conn.close()
    summ = summarize(scores)

    print("\n[기존 검색기 · 후기판 기본 검색] (유형 대신 정답 형식으로 묶음)")
    print(f"  {'묶음':<10}{'n':>4}  {'문서Hit@5':>9}  {'MRR@10':>6}")
    for name in ["all", "hwp", "기타형식"]:
        if name in summ:
            s = summ[name]
            print(f"  {name:<10}{s.n:>4}  {s.doc_hit5 * 100:8.1f}%  {s.mrr10:6.3f}")
    zero = [k for k, v in raw["results"].items() if not v]
    print(f"  결과 0건 문항: {len(zero)}개 · 검색 오류: {len(raw['errors'])}개")

    compare = None
    if args.compare:
        new = {s["id"]: s for s in json.loads(args.compare.read_text(encoding="utf-8"))["scores"]}
        hwp = [s for s in scores if s.type == "hwp" and s.id in new]
        only_new = [s.id for s in hwp if new[s.id]["doc_hit5"] and not s.doc_hit5]
        only_old = [s.id for s in hwp if s.doc_hit5 and not new[s.id]["doc_hit5"]]
        new_hit = sum(new[s.id]["doc_hit5"] for s in hwp) / len(hwp) if hwp else 0.0
        old_hit = sum(s.doc_hit5 for s in hwp) / len(hwp) if hwp else 0.0
        print(
            f"\n[HWP 정답 문항 {len(hwp)}개 비교] "
            f"신규 {new_hit * 100:.1f}% · 기존 {old_hit * 100:.1f}%"
        )
        print(f"  신규만 찾음 {len(only_new)}: {', '.join(only_new) or '-'}")
        print(f"  기존만 찾음 {len(only_old)}: {', '.join(only_old) or '-'}")
        compare = {"against": args.compare.name, "hwp_n": len(hwp), "new_hit5": new_hit,
                   "old_hit5": old_hit, "only_new": only_new, "only_old": only_old}  # fmt: skip

    if not args.no_save:
        RESULTS_DIR.mkdir(exist_ok=True)
        path = RESULTS_DIR / f"{date.today().isoformat()}_baseline_legacy.json"
        payload = {
            "config": "baseline_legacy",
            "date": date.today().isoformat(),
            "pack": f"{pack.name} {pack.version}",
            "summary": {k: asdict(v) for k, v in summ.items()},
            "scores": [asdict(s) for s in scores],
            "zero_result": sorted(zero),
            "errors": raw["errors"],
            "compare": compare,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  저장: eval/results/{path.name}")


if __name__ == "__main__":
    main()
