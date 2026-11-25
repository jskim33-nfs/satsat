"""평가 실행: 문항의 정답 파일 → 색인 문서 ID, 검색, 채점.

결과에는 문항 id·유형·숫자만 담는다 (질문 원문·파일 경로 없음).
"""

from __future__ import annotations

import time
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import PureWindowsPath

import sqlcipher3

from satsat.evaluation.metrics import QuestionScore, Summary, score_question, summarize
from satsat.evaluation.questions import Question
from satsat.search.provider import SearchProvider, SearchRequest

RETRIEVE_PAGES = 100  # 문서 순위를 만들 쪽 후보 수 (문서 R@5·MRR@10에 충분히)

# 구성 이름 → 검색 요청 옵션. 새 구성 요소(벡터·재정렬)는 여기에 추가한다.
CONFIGS: dict[str, dict] = {
    "bm25": {"expand": False, "vectors": False},
    "bm25+dict": {"expand": True, "vectors": False},
    "vector": {"lexical": False, "vectors": True},
    "default": {"expand": True, "vectors": True},  # 키워드 + 사전 + 벡터 (RRF)
}


def _norm_path(p: str) -> str:
    parts = PureWindowsPath(unicodedata.normalize("NFC", p.strip())).parts
    return "\\".join(parts).lower()


@dataclass(frozen=True)
class Resolved:
    """정답 파일 경로를 색인 문서(내용 해시)로 바꾼 결과."""

    docs: dict[str, str]  # 정규화 경로 → sha256 (색인 완료 문서)
    status: dict[str, str]  # 정규화 경로 → 파일 상태 (완료가 아닌 것)


def resolve_paths(conn: sqlcipher3.Connection, paths: set[str]) -> Resolved:
    """원본 폴더 기준 경로(rel_path) 일치, 없으면 경로 끝부분이 하나만 맞을 때 그것."""
    rows = [
        (_norm_path(rel), sha, status)
        for rel, sha, status in conn.execute(
            "SELECT rel_path, sha256, status FROM files WHERE status != 'deleted'"
        )
    ]
    by_rel = {rel: (sha, st) for rel, sha, st in rows}
    docs: dict[str, str] = {}
    status: dict[str, str] = {}
    for raw in paths:
        key = _norm_path(raw)
        hit = by_rel.get(key)
        if hit is None:
            tails = [(sha, st) for rel, sha, st in rows if rel.endswith("\\" + key)]
            hit = tails[0] if len(tails) == 1 else None
        if hit is None:
            status[key] = "not_found"
        elif hit[1] == "done":
            docs[key] = hit[0]
        else:
            status[key] = hit[1]
    return Resolved(docs, status)


@dataclass
class EvalReport:
    config: str
    scores: list[QuestionScore]
    summary: dict[str, Summary]
    skipped: dict[str, str] = field(default_factory=dict)  # 문항 id → 사유
    unresolved: dict[str, list[str]] = field(default_factory=dict)  # 문항 id → 파일 상태 목록
    latency_ms_median: float = 0.0

    def to_json(self) -> dict:
        return {
            "config": self.config,
            "summary": {k: asdict(v) for k, v in self.summary.items()},
            "scores": [asdict(s) for s in self.scores],
            "skipped": self.skipped,
            "unresolved": self.unresolved,
            "latency_ms_median": self.latency_ms_median,
        }


def run_eval(
    conn: sqlcipher3.Connection,
    provider: SearchProvider,
    questions: list[Question],
    config: str = "default",
) -> EvalReport:
    if config not in CONFIGS:
        raise ValueError(f"알 수 없는 구성: {config} (가능: {', '.join(CONFIGS)})")
    options = CONFIGS[config]
    resolved = resolve_paths(conn, {a.doc for q in questions for a in q.answers})

    scores: list[QuestionScore] = []
    skipped: dict[str, str] = {}
    unresolved: dict[str, list[str]] = {}
    latencies: list[float] = []
    for q in questions:
        if not q.answers:
            skipped[q.id] = "정답 문서 없음 (no_answer·recall — 답변·리콜 평가에서)"
            continue
        answer_docs: set[str] = set()
        answer_pages: set[tuple[str, int]] = set()
        missing: list[str] = []
        for a in q.answers:
            key = _norm_path(a.doc)
            sha = resolved.docs.get(key)
            if sha is None:
                missing.append(resolved.status.get(key, "not_found"))
                continue
            answer_docs.add(sha)
            answer_pages.update((sha, p) for p in a.pages)
        if missing:
            unresolved[q.id] = missing
        if not answer_docs:
            skipped[q.id] = "정답 파일이 색인에 없음"
            continue
        t = time.perf_counter()
        hits = provider.search(SearchRequest(q.question, k=RETRIEVE_PAGES, **options))
        latencies.append((time.perf_counter() - t) * 1000)
        pages = [(h.doc_id, h.page_no) for h in hits]
        scores.append(score_question(q.id, q.type, pages, answer_docs, answer_pages))

    latencies.sort()
    return EvalReport(
        config=config,
        scores=scores,
        summary=summarize(scores),
        skipped=skipped,
        unresolved=unresolved,
        latency_ms_median=latencies[len(latencies) // 2] if latencies else 0.0,
    )
