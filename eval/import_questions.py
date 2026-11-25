"""평가셋 작성 양식(xlsx) → questions.jsonl.

  .venv\\Scripts\\python eval/import_questions.py
  .venv\\Scripts\\python eval/import_questions.py --xlsx <양식> --out <jsonl> --force

기본값: 도메인 팩 eval 폴더의 '평가셋_작성양식.xlsx' → 팩의 eval 경로(questions.jsonl).
두 파일 모두 git 제외 경로다. 화면에는 유형별 문항 수만 출력한다.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

from satsat.config import REPO_ROOT
from satsat.domain import load_pack
from satsat.evaluation import QuestionError, import_xlsx, write_jsonl

TEMPLATE_NAME = "평가셋_작성양식.xlsx"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="평가셋 양식 변환")
    ap.add_argument("--pack", default=os.environ.get("SATSAT_DOMAIN_PACK", "fire-investigation"))
    ap.add_argument("--xlsx", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--force", action="store_true", help="기존 jsonl 덮어쓰기")
    args = ap.parse_args(argv)

    pack = load_pack(REPO_ROOT / "domains", args.pack)
    out = args.out or pack.eval_path
    if out is None:
        sys.exit("pack.yaml에 eval 경로가 없습니다. --out을 지정하세요.")
    src = args.xlsx or pack.root / "eval" / TEMPLATE_NAME
    if not src.exists():
        sys.exit(f"작성 양식이 없습니다: {src}")
    if out.exists() and not args.force:
        sys.exit(f"{out.name}이 이미 있습니다. 덮어쓰려면 --force")
    try:
        questions = import_xlsx(src)
    except (QuestionError, ValueError) as e:
        sys.exit(f"변환 실패: {e}")
    write_jsonl(questions, out)
    counts = Counter(q.type for q in questions)
    print(
        f"{len(questions)}문항 → {out.name}: " + " · ".join(f"{k} {v}" for k, v in counts.items())
    )


if __name__ == "__main__":
    main()
