"""검색 평가 실행 (EVALUATION.md 5절).

  .venv\\Scripts\\python eval/run_eval.py --config default
  .venv\\Scripts\\python eval/run_eval.py --config all --data-dir E:\\satsat-data --embedder bge-m3

평가셋: 도메인 팩의 eval 경로(pack.yaml `eval`, 기본 eval/questions.jsonl).
결과: eval/results/<날짜>_<구성>.json (git 제외). 화면·결과에는 문항 id와 숫자만.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from satsat.cli import open_storage
from satsat.config import load_settings
from satsat.domain import load_pack
from satsat.evaluation import CONFIGS, EvalReport, load_questions, run_eval
from satsat.index import KoreanTokenizer, load_lexical
from satsat.index.neardup import load_groups
from satsat.index.vectors import load_vectors
from satsat.models import EMBEDDERS, make_embedder
from satsat.models.registry import make_reranker
from satsat.search import LocalSearchProvider
from satsat.search import expand as expand_mod
from satsat.search import provider as provider_mod

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _pct(v: float | None) -> str:
    return "   -  " if v is None else f"{v * 100:5.1f}%"


def print_report(rep: EvalReport) -> None:
    print(f"\n[{rep.config}] 검색 중앙값 {rep.latency_ms_median:.1f}ms")
    print(
        f"  {'유형':<16}{'n':>4}  {'문서Hit@5':>9}  {'문서R@5':>7}"
        f"  {'쪽Hit@5':>7} (n)  {'MRR@10':>6}  {'문서R@20':>8}"
    )
    if not rep.summary:
        print("  채점할 문항이 없습니다 (정답 문서가 있는 문항 0건).")
    order = ["all", *sorted(k for k in rep.summary if k != "all")] if rep.summary else []
    for name in order:
        s = rep.summary[name]
        print(
            f"  {name:<16}{s.n:>4}  {_pct(s.doc_hit5):>9}  {_pct(s.doc_recall5):>7}"
            f"  {_pct(s.page_hit5):>7}"
            f" ({s.page_n:>2})  {s.mrr10:6.3f}  {_pct(s.doc_recall20):>8}"
        )
    misses = [s.id for s in rep.scores if s.doc_hit5 == 0]
    if misses:
        print(f"  상위 5문서에 정답 없음: {', '.join(misses)}")
    if rep.skipped:
        print(f"  평가 제외 {len(rep.skipped)}건: {', '.join(sorted(rep.skipped))}")
    if rep.unresolved:
        detail = ", ".join(f"{q}({'/'.join(v)})" for q, v in sorted(rep.unresolved.items()))
        print(f"  정답 파일 일부가 색인에 없음: {detail}")


def respell(questions: list, vocab) -> list:
    """표기 흔들림 질문 세트 (D-27): 문항마다 자료에 흔한 3음절 이상 낱말 하나를 규칙상 다른 표기
    (자료에서 더 드문 쪽)로 바꾼다. 바꿀 낱말이 없는 문항은 뺀다. 다르게 적은 질의를 흉내 낸 것."""
    from dataclasses import replace

    from satsat.search.variants import MIN_SYLLABLES, base_words, spellings

    out = []
    for q in questions:
        best = None
        for w in dict.fromkeys(base_words(q.question)):
            n = vocab.get(w, 0)
            if len(w) < MIN_SYLLABLES or n == 0:
                continue
            alts = [v for v in spellings(w) if vocab.get(v, 0) < n]
            if alts and (best is None or n > best[2]):
                best = (w, alts[0], n)
        if best:
            out.append(replace(q, question=q.question.replace(best[0], best[1], 1)))
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="샅샅 검색 평가")
    ap.add_argument("--config", default="default", help=f"{', '.join(CONFIGS)} 또는 all")
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--pack", help="도메인 팩 (기본: SATSAT_DOMAIN_PACK)")
    ap.add_argument("--questions", type=Path, help="평가셋 경로 (기본: 팩의 eval)")
    ap.add_argument("--embedder", help=f"벡터 색인 임베딩 키 ({', '.join(EMBEDDERS)})")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--query-cpu", action="store_true", help="질문 임베딩 CPU (웹 기본)")
    ap.add_argument("--reranker", help="재정렬 모델 (qwen3-reranker), 없으면 재정렬 안 함")
    ap.add_argument("--no-groups", action="store_true", help="유사 중복 묶음 없이 문서 단위로 채점")
    ap.add_argument(
        "--respell", action="store_true", help="표기 흔들림 질문 세트로 (낱말 하나를 다른 표기로)"
    )
    args = ap.parse_args(argv)

    env = dict(os.environ)
    if args.data_dir:
        env["SATSAT_DATA_DIR"] = str(args.data_dir)
    if args.pack:
        env["SATSAT_DOMAIN_PACK"] = args.pack
    settings = load_settings(env)
    pack = load_pack(settings.domains_dir, settings.domain_pack)
    qpath = args.questions or pack.eval_path
    if qpath is None or not qpath.exists():
        sys.exit("평가셋이 없습니다. eval/import_questions.py로 작성 양식을 변환하세요.")
    questions = load_questions(qpath)
    configs = list(CONFIGS) if args.config == "all" else [args.config]
    if not args.embedder:
        skipped = [c for c in configs if CONFIGS[c].get("vectors", True)]
        configs = [c for c in configs if c not in skipped]
        if skipped:
            print(f"벡터 구성 건너뜀(--embedder 없음): {', '.join(skipped)}")

    st = open_storage(settings)
    conn = st.connect()
    lexical = load_lexical(conn, KoreanTokenizer())
    vectors = embedder = None
    if args.embedder:
        embedder = make_embedder(args.embedder)
        embedder.query_on_cpu = args.query_cpu
        vectors = load_vectors(st, conn, args.embedder, embedder)
        if vectors.stale_docs:
            print(f"경고: 모델 버전이 달라 빠진 문서 {vectors.stale_docs}건 (cli embed로 갱신)")
    reranker = make_reranker(args.reranker) if args.reranker else None
    provider = LocalSearchProvider(
        conn, lexical, pack.glossary, vectors=vectors, embedder=embedder, reranker=reranker
    )
    index_info = {
        r[0]: {"model": r[1], "version": r[2], "doc_count": r[4]}
        for r in conn.execute("SELECT * FROM index_info")
    }
    n_docs = len(lexical.title_shas)
    group_of = None if args.no_groups else load_groups(conn)
    if args.respell:
        n_before = len(questions)
        questions = respell(questions, provider.vocab)
        print(f"표기 흔들림 세트: {n_before}문항 중 바꿀 낱말이 있는 {len(questions)}문항")
    print(f"팩 {pack.name} {pack.version} · 문항 {len(questions)} · 색인 문서 {n_docs}")

    for cfg in configs:
        rep = run_eval(conn, provider, questions, cfg, group_of)
        print_report(rep)
        if not args.no_save:
            RESULTS_DIR.mkdir(exist_ok=True)
            tag = f"{cfg}_{args.embedder}" if CONFIGS[cfg].get("vectors", True) else cfg
            if args.respell:
                tag += "_respell"
            out = RESULTS_DIR / f"{date.today().isoformat()}_{tag}.json"
            payload = rep.to_json() | {
                "date": date.today().isoformat(),
                "pack": f"{pack.name} {pack.version}",
                "glossary_terms": len(pack.glossary),
                "near_dup_groups": not args.no_groups,
                "index": index_info,
                "params": {
                    "synonym_weight": expand_mod.SYNONYM_WEIGHT,
                    "related_weight": expand_mod.RELATED_WEIGHT,
                    "title_weight": provider_mod.TITLE_WEIGHT,
                    "vector_weight": provider_mod.VECTOR_WEIGHT,
                    "embedder": args.embedder,
                    "candidate_chunks": provider_mod.CANDIDATE_CHUNKS,
                    "variant_vector": provider_mod.VARIANT_VECTOR,
                    "respell": args.respell,
                },
            }
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"  저장: eval/results/{out.name}")
    conn.close()


if __name__ == "__main__":
    main()
