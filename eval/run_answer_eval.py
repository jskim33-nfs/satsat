"""답변 평가 (EVALUATION.md 2절 '답변', PRD 완료 기준 6·7).

  .venv\\Scripts\\python eval/run_answer_eval.py --pack fire-investigation
      --embedder qwen3-embedding-4b --model ollama:gemma4:31b

지표 (문항 id와 숫자만 저장):
- 환각률: no_answer 문항에서 "확인되지 않음"이 아닌 답을 낸 비율 (목표 0%)
- 답변율: 정답 문서가 있는 문항에서 답을 낸 비율
- 근거 정확도: 답을 낸 문항 중 인용한 근거에 정답 문서가 있는 비율
- 검색 상한: 모델에 넘긴 근거 묶음에 정답 문서가 있었던 비율 (답변 모델 탓이 아닌 놓침 구분)
- 버린 문장 비율: 근거 검증에서 버린 문장 / 모델이 쓴 문장
- 낮춘 인용: 원문 인용이라 했지만 근거에 없어 AI 요약으로 바꾼 문장
- 바로잡은 인용: 원문 인용이 근거와 거의 같아(글자 90% 이상) 근거 원문 그대로로 고친 문장
--show 를 주면 답변 문장을 화면에만 보여 준다 (파일에 저장하지 않음).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from satsat.answer import answer
from satsat.cli import open_storage
from satsat.config import load_settings
from satsat.domain import load_pack
from satsat.evaluation import load_questions, resolve_paths
from satsat.evaluation.runner import _norm_path
from satsat.index import KoreanTokenizer, load_lexical
from satsat.index.neardup import load_groups
from satsat.index.vectors import load_vectors
from satsat.models import EMBEDDERS, make_chat, make_embedder
from satsat.models.registry import make_reranker
from satsat.search import LocalSearchProvider
from satsat.search.provider import SearchRequest

RESULTS_DIR = Path(__file__).resolve().parent / "results"
EVIDENCE_HITS = 20  # 웹 /api/answer와 같게


def _pct(n: float, d: float) -> str:
    return f"{n / d * 100:5.1f}%" if d else "   -  "


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="샅샅 답변 평가")
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--pack")
    ap.add_argument("--embedder", help=f"벡터 검색 ({', '.join(EMBEDDERS)}); 없으면 키워드만")
    ap.add_argument("--model", required=True, help="답변 모델 '<제공자>:<모델>'")
    ap.add_argument("--query-cpu", action="store_true", help="질문 임베딩 CPU (웹 기본)")
    ap.add_argument("--reranker", help="재정렬 모델 (qwen3-reranker, bge-reranker)")
    ap.add_argument("--only", help="문항 id 쉼표 목록")
    ap.add_argument("--show", action="store_true", help="답변 문장을 화면에 표시 (저장 안 함)")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args(argv)

    env = dict(os.environ)
    if args.data_dir:
        env["SATSAT_DATA_DIR"] = str(args.data_dir)
    if args.pack:
        env["SATSAT_DOMAIN_PACK"] = args.pack
    settings = load_settings(env)
    pack = load_pack(settings.domains_dir, settings.domain_pack)
    if pack.eval_path is None or not pack.eval_path.exists():
        sys.exit("평가셋이 없습니다.")
    questions = load_questions(pack.eval_path)
    if args.only:
        wanted = set(args.only.split(","))
        questions = [q for q in questions if q.id in wanted]
    chat = make_chat(settings, args.model)

    st = open_storage(settings)
    conn = st.connect()
    lexical = load_lexical(conn, KoreanTokenizer())
    vectors = embedder = None
    if args.embedder:
        embedder = make_embedder(args.embedder)
        embedder.query_on_cpu = args.query_cpu
        vectors = load_vectors(st, conn, args.embedder, embedder)
    reranker = make_reranker(args.reranker) if args.reranker else None
    provider = LocalSearchProvider(
        conn, lexical, pack.glossary, vectors=vectors, embedder=embedder, reranker=reranker
    )
    resolved = resolve_paths(conn, {a.doc for q in questions for a in q.answers})
    prompt = pack.prompts.get("answer", "")
    group_of = load_groups(conn)
    print(f"모델 {chat.model_id} · 문항 {len(questions)} · 검색 {args.embedder or '키워드만'}")

    rows = []
    for i, q in enumerate(questions, 1):
        answer_docs = {
            resolved.docs[k] for a in q.answers if (k := _norm_path(a.doc)) in resolved.docs
        }
        if q.answers and not answer_docs:
            continue  # 정답 파일이 색인에 없음
        hits = provider.search(SearchRequest(q.question, k=EVIDENCE_HITS))
        res = answer(conn, q.question, hits, chat, pack_prompt=prompt, group_of=group_of)
        written = len(res.sentences) + res.dropped
        row = {
            "id": q.id,
            "no_answer": not q.answers,
            "found": res.found,
            "error": res.error,
            "evidence_has_answer": bool(answer_docs & {e.doc_id for e in res.evidence}),
            "cited_has_answer": bool(answer_docs & {e.doc_id for e in res.cited}),
            "sentences": len(res.sentences),
            "dropped": res.dropped,
            "written": written,
            "downgraded": sum(s.downgraded for s in res.sentences),
            "fixed": sum(s.fixed for s in res.sentences),
            "quotes": sum(s.kind == "quote" for s in res.sentences),
            "seconds": round(res.seconds, 1),
        }
        rows.append(row)
        mark = "답" if res.found else "없음"
        print(f"  [{i}/{len(questions)}] {q.id} {mark} {res.seconds:.0f}초"
              + (f" 오류 {res.error}" if res.error else ""), flush=True)  # fmt: skip
        if args.show:
            for s in res.sentences:
                cites = ",".join(f"{n}" for n in s.evidence)
                print(f"      ({'인용' if s.kind == 'quote' else '요약'}) {s.text} [{cites}]")
    conn.close()

    na = [r for r in rows if r["no_answer"]]
    ans = [r for r in rows if not r["no_answer"]]
    found = [r for r in ans if r["found"]]
    written = sum(r["written"] for r in rows)
    secs = sorted(r["seconds"] for r in rows if r["seconds"])
    summary = {
        "no_answer_n": len(na),
        "hallucination": sum(r["found"] for r in na) / len(na) if na else None,
        "answerable_n": len(ans),
        "answer_rate": len(found) / len(ans) if ans else None,
        "citation_accuracy": sum(r["cited_has_answer"] for r in found) / len(found)
        if found
        else None,
        "retrieval_ceiling": sum(r["evidence_has_answer"] for r in ans) / len(ans) if ans else None,
        "dropped_ratio": sum(r["dropped"] for r in rows) / written if written else 0.0,
        "downgraded_quotes": sum(r["downgraded"] for r in rows),
        "fixed_quotes": sum(r.get("fixed", 0) for r in rows),
        "quotes": sum(r["quotes"] for r in rows),
        "errors": sum(bool(r["error"]) for r in rows),
        "seconds_median": secs[len(secs) // 2] if secs else 0.0,
    }
    print(f"\n[{chat.model_id}]")
    print(f"  환각률 (자료 없음 {len(na)}문항): "
          f"{_pct(sum(r['found'] for r in na), len(na))}")  # fmt: skip
    print(f"  답변율 ({len(ans)}문항): {_pct(len(found), len(ans))}")
    print(f"  근거 정확도 (답한 {len(found)}문항): "
          f"{_pct(sum(r['cited_has_answer'] for r in found), len(found))}")  # fmt: skip
    print(f"  검색 상한 (근거 묶음에 정답 문서): "
          f"{_pct(sum(r['evidence_has_answer'] for r in ans), len(ans))}")  # fmt: skip
    print(f"  버린 문장 {sum(r['dropped'] for r in rows)}/{written} · "
          f"낮춘 인용 {summary['downgraded_quotes']}/"
          f"{summary['quotes'] + summary['downgraded_quotes']}"
          f" · 바로잡은 인용 {summary['fixed_quotes']}"
          f" · 오류 {summary['errors']} · 중앙값 {summary['seconds_median']}초")  # fmt: skip
    hall = [r["id"] for r in na if r["found"]]
    if hall:
        print(f"  자료 없음인데 답한 문항: {', '.join(hall)}")
    miss = [r["id"] for r in found if not r["cited_has_answer"]]
    if miss:
        print(f"  정답 문서를 인용하지 않은 답: {', '.join(miss)}")

    if not args.no_save:
        RESULTS_DIR.mkdir(exist_ok=True)
        tag = args.model.replace(":", "_").replace("/", "_")
        out = RESULTS_DIR / f"{date.today().isoformat()}_answer_{tag}.json"
        out.write_text(json.dumps({"model": chat.model_id, "embedder": args.embedder,
                                   "date": date.today().isoformat(), "summary": summary,
                                   "rows": rows}, ensure_ascii=False, indent=1),
                       encoding="utf-8")  # fmt: skip
        print(f"  저장: eval/results/{out.name}")


if __name__ == "__main__":
    main()
