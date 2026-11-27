"""평가셋 문항 (EVALUATION.md 1절).

questions.jsonl 한 줄 = 문항 하나:
  {"id", "question", "type", "answers": [{"doc": 원본 폴더 기준 경로, "pages": [쪽...]}],
   "must_include_terms": [...], "note"}

작성 양식(xlsx, '질문' 시트) 열:
  id · 질문 · 유형 · 정답 파일 · 정답 페이지 · 꼭 나와야 할 단어 · 메모
- 정답 파일이 여럿이면 줄바꿈 또는 ';'로 나누고, 정답 페이지도 같은 순서로 ';'로 나눈다.
- 페이지: "12,13" · "12-14" · 비우면 문서 단위만 평가.
- 질문이 비었거나 "(예시)"로 시작하는 행은 건너뛴다.
- 유형은 선택: 비우면 `unspecified`, 정답 파일까지 비면 `no_answer`(자료에 없는 질문).
- 정답 파일은 아는 것 1~2개면 된다 (주 지표가 Hit@5, 빠진 정답은 판정표로 보충).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from satsat.evaluation.xlsx import read_sheet

QUESTION_TYPES = (
    "exact_term", "no_term", "visual", "scanned", "image_text_link", "excel", "recall",
    "no_answer", "unspecified",
    # 실무 난도 질문 (2026-11-28): 표 값을 더해야 하는 질문 · 관련 자료 전부 · 여러 판 중 특정 판
    "aggregate", "find_all", "version",
)  # fmt: skip
UNSPECIFIED = "unspecified"  # 유형은 선택 — 비우면 이것(정답도 비면 no_answer)
SHEET_NAME = "질문"


class QuestionError(ValueError):
    pass


@dataclass(frozen=True)
class Answer:
    doc: str
    pages: tuple[int, ...] = ()


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    type: str
    answers: tuple[Answer, ...] = ()
    must_include_terms: tuple[str, ...] = ()
    note: str = ""


def parse_pages(text: str) -> tuple[int, ...]:
    pages: list[int] = []
    for part in re.split(r"[,\s]+", text.strip().lstrip("'")):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*[-~]\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a or b - a > 500:
                raise QuestionError(f"페이지 범위가 이상합니다: {part}")
            pages.extend(range(a, b + 1))
        elif part.isdigit():
            pages.append(int(part))
        else:
            raise QuestionError(f"페이지 형식을 알 수 없습니다: {part}")
    if any(p < 1 for p in pages):
        raise QuestionError("페이지는 1부터 셉니다.")
    return tuple(dict.fromkeys(pages))


def _validate(q: Question) -> None:
    if q.type not in QUESTION_TYPES:
        raise QuestionError(f"{q.id}: 알 수 없는 유형 '{q.type}'")
    if not q.question.strip():
        raise QuestionError(f"{q.id}: 질문이 비었습니다.")
    if q.type == "no_answer" and q.answers:
        raise QuestionError(f"{q.id}: no_answer 문항에는 정답 파일을 쓰지 않습니다.")
    if q.type not in ("no_answer", "recall") and not q.answers:
        raise QuestionError(f"{q.id}: 정답 파일이 없습니다.")


def load_questions(path: Path) -> list[Question]:
    out: list[Question] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as e:
            raise QuestionError(f"{n}번째 줄: JSON 오류") from e
        q = Question(
            id=str(raw["id"]),
            question=str(raw["question"]),
            type=str(raw["type"]),
            answers=tuple(
                Answer(str(a["doc"]), tuple(int(p) for p in a.get("pages") or ()))
                for a in raw.get("answers") or ()
            ),
            must_include_terms=tuple(raw.get("must_include_terms") or ()),
            note=str(raw.get("note") or ""),
        )
        _validate(q)
        out.append(q)
    ids = [q.id for q in out]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise QuestionError(f"문항 id 중복: {sorted(dup)}")
    return out


def questions_from_rows(rows: list[list[str]]) -> list[Question]:
    out: list[Question] = []
    for n, row in enumerate(rows[1:], 2):  # 1행은 머리글
        cells = [c.strip() for c in row] + [""] * (7 - len(row))
        qid, text, qtype, docs, pages, terms, note = cells[:7]
        if not text or text.startswith("(예시)"):
            continue
        if not qid:
            raise QuestionError(f"{n}행: id가 비었습니다.")
        doc_list = [d.strip() for d in re.split(r"[;\n]", docs) if d.strip()]
        page_list = pages.split(";") if pages else []
        if len(page_list) > 1 and len(page_list) != len(doc_list):
            raise QuestionError(f"{qid}: 정답 파일 수와 ';'로 나눈 페이지 묶음 수가 다릅니다.")
        answers = []
        for i, d in enumerate(doc_list):
            p = page_list[i] if len(page_list) > 1 else (page_list[0] if page_list else "")
            try:
                answers.append(Answer(d.replace("/", "\\"), parse_pages(p)))
            except QuestionError as e:
                raise QuestionError(f"{qid}: {e}") from e
        if not qtype:
            qtype = UNSPECIFIED if answers else "no_answer"
        q = Question(
            id=qid,
            question=text,
            type=qtype,
            answers=tuple(answers),
            must_include_terms=tuple(t.strip() for t in re.split(r"[,;]", terms) if t.strip()),
            note=note,
        )
        _validate(q)
        out.append(q)
    ids = [q.id for q in out]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise QuestionError(f"문항 id 중복: {sorted(dup)}")
    return out


def import_xlsx(path: Path) -> list[Question]:
    return questions_from_rows(read_sheet(path, SHEET_NAME))


def write_jsonl(questions: list[Question], path: Path) -> None:
    lines = []
    for q in questions:
        d = asdict(q)
        d["answers"] = [{"doc": a.doc, "pages": list(a.pages)} for a in q.answers]
        d["must_include_terms"] = list(q.must_include_terms)
        lines.append(json.dumps(d, ensure_ascii=False))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
