"""검색 평가 지표 (EVALUATION.md 2절). 순수 함수.

- 문서 Hit@k (주 지표): 정답 문서 중 하나라도 상위 k개 문서에 들었는가 — 정답을 다 적지 않아도 성립
- 문서 Recall@k: 정답 문서 중 상위 k개 문서(쪽 결과에서 처음 나온 순서)에 든 비율
- 쪽 Hit@k: 정답 (문서, 쪽) 중 하나라도 상위 k개 쪽 결과에 들었는가 — 정답 쪽이 지정된 문항만
- 페이지 Recall@k: 정답 (문서, 쪽) 중 상위 k개 쪽에 든 비율 (참고용, 정답 쪽이 많으면 낮음)
- MRR@k: 상위 k개 문서에서 첫 정답 문서 순위의 역수 (없으면 0)
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass


def doc_ranking(pages: Sequence[tuple[str, int]]) -> list[str]:
    return list(dict.fromkeys(doc for doc, _ in pages))


def recall_at(ranked: Sequence, relevant: set, k: int) -> float:
    if not relevant:
        raise ValueError("정답이 비었습니다.")
    return len(relevant & set(ranked[:k])) / len(relevant)


def mrr_at(ranked: Sequence, relevant: set, k: int) -> float:
    for i, key in enumerate(ranked[:k], 1):
        if key in relevant:
            return 1.0 / i
    return 0.0


@dataclass(frozen=True)
class QuestionScore:
    id: str
    type: str
    doc_hit5: float
    doc_recall5: float
    page_hit5: float | None
    page_recall5: float | None
    mrr10: float
    first_doc_rank: int | None  # 첫 정답 문서 순위 (상위 100쪽 안에서), 없으면 None
    doc_recall20: float = 0.0  # '전부 찾기'(정답 10건 이상) 질문용 — 상위 20문서 재현율


def score_question(
    qid: str,
    qtype: str,
    pages: Sequence[tuple[str, int]],
    answer_docs: set[str],
    answer_pages: set[tuple[str, int]],
    group_of: Mapping[str, str] | None = None,
) -> QuestionScore:
    """group_of가 있으면 문서 지표는 유사 중복 묶음 단위 (화면에서 한 카드). 쪽 지표는 그대로."""
    if group_of:
        docs = doc_ranking([(group_of.get(d, d), p) for d, p in pages])
        answer_docs = {group_of.get(d, d) for d in answer_docs}
    else:
        docs = doc_ranking(pages)
    first = next((i for i, d in enumerate(docs, 1) if d in answer_docs), None)
    return QuestionScore(
        id=qid,
        type=qtype,
        doc_hit5=float(bool(answer_docs & set(docs[:5]))),
        doc_recall5=recall_at(docs, answer_docs, 5),
        page_hit5=float(bool(answer_pages & set(pages[:5]))) if answer_pages else None,
        page_recall5=recall_at(pages, answer_pages, 5) if answer_pages else None,
        mrr10=mrr_at(docs, answer_docs, 10),
        first_doc_rank=first,
        doc_recall20=recall_at(docs, answer_docs, 20),
    )


@dataclass(frozen=True)
class Summary:
    n: int
    doc_hit5: float
    doc_recall5: float
    page_hit5: float | None
    page_recall5: float | None
    page_n: int
    mrr10: float
    doc_recall20: float = 0.0


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def summarize(scores: Iterable[QuestionScore]) -> dict[str, Summary]:
    """'all'과 유형별 요약."""
    groups: dict[str, list[QuestionScore]] = defaultdict(list)
    for s in scores:
        groups["all"].append(s)
        groups[s.type].append(s)
    out: dict[str, Summary] = {}
    for name, items in groups.items():
        paged = [s for s in items if s.page_recall5 is not None]
        out[name] = Summary(
            n=len(items),
            doc_hit5=_mean([s.doc_hit5 for s in items]),
            doc_recall5=_mean([s.doc_recall5 for s in items]),
            page_hit5=_mean([s.page_hit5 or 0.0 for s in paged]) if paged else None,
            page_recall5=_mean([s.page_recall5 or 0.0 for s in paged]) if paged else None,
            page_n=len(paged),
            mrr10=_mean([s.mrr10 for s in items]),
            doc_recall20=_mean([s.doc_recall20 for s in items]),
        )
    return out
