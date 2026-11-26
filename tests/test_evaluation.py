"""평가 테스트: xlsx 읽기, 양식 → 문항, 지표 계산, 정답 경로 → 문서 ID, 평가 실행."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.domain.models import Glossary, Term
from satsat.evaluation import (
    Answer,
    Question,
    QuestionError,
    import_xlsx,
    load_questions,
    mrr_at,
    recall_at,
    resolve_paths,
    run_eval,
    write_jsonl,
)
from satsat.evaluation.metrics import score_question, summarize
from satsat.evaluation.questions import parse_pages, questions_from_rows
from satsat.evaluation.xlsx import read_sheet
from satsat.index import KoreanTokenizer, load_lexical
from satsat.ingest import process_pending, sync
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

HEADER = ["id", "질문", "유형", "정답 파일", "정답 페이지", "꼭 나와야 할 단어", "메모"]


# ───────── xlsx ─────────


def _make_xlsx(path: Path, rows: list[list[str | int]]) -> Path:
    """공유 문자열·인라인 문자열·숫자 셀을 섞은 최소 xlsx ('안내' 시트가 먼저)."""
    shared: list[str] = []
    xml_rows = []
    for r, row in enumerate(rows, 1):
        cells = []
        for c, v in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if v == "":
                continue
            if isinstance(v, int):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            elif c == 1:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>')
            else:
                shared.append(v)
                cells.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    m = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{m}" xmlns:r="{rel}"><sheets>'
            '<sheet name="안내" sheetId="2" r:id="rId2"/>'
            '<sheet name="질문" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>',
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="{m}">' + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>",
        )
        zf.writestr("xl/worksheets/sheet1.xml", f'<worksheet xmlns="{m}"><sheetData>'
                    + "".join(xml_rows) + "</sheetData></worksheet>")  # fmt: skip
        zf.writestr("xl/worksheets/sheet2.xml", f'<worksheet xmlns="{m}"><sheetData/></worksheet>')
    return path


def test_read_sheet_by_name_with_gaps(tmp_path: Path) -> None:
    p = _make_xlsx(tmp_path / "a.xlsx", [HEADER, ["q001", "질문 하나", "", "", 12]])
    rows = read_sheet(p, "질문")
    assert rows[0] == HEADER
    assert rows[1] == ["q001", "질문 하나", "", "", "12"]
    assert read_sheet(p) == []  # 첫 시트(안내)는 비어 있음
    with pytest.raises(ValueError):
        read_sheet(p, "없는시트")


def test_import_xlsx_skips_example_and_empty(tmp_path: Path) -> None:
    p = _make_xlsx(
        tmp_path / "a.xlsx",
        [
            HEADER,
            ["q001", "(예시) 지우고 쓰세요", "no_term", "a.pptx", "1", "", ""],
            ["q002", "접근 제어 정책", "exact_term", "폴더\\지침.pdf", "2-3", "ISMS, AC", ""],
            ["q003", "", "", "", "", "", ""],
            ["q004", "자료에 없는 질문", "no_answer", "", "", "", "메모"],
        ],
    )
    qs = import_xlsx(p)
    assert [q.id for q in qs] == ["q002", "q004"]
    assert qs[0].answers == (Answer("폴더\\지침.pdf", (2, 3)),)
    assert qs[0].must_include_terms == ("ISMS", "AC")
    out = tmp_path / "q.jsonl"
    write_jsonl(qs, out)
    assert load_questions(out) == qs
    assert json.loads(out.read_text(encoding="utf-8").splitlines()[0])["answers"][0]["pages"] == [
        2,
        3,
    ]


# ───────── 양식 규칙 ─────────


def test_parse_pages() -> None:
    assert parse_pages("'12,13") == (12, 13)
    assert parse_pages("3-5, 9") == (3, 4, 5, 9)
    assert parse_pages("") == ()
    for bad in ("0", "5-3", "십이"):
        with pytest.raises(QuestionError):
            parse_pages(bad)


def test_multiple_answer_files_with_page_groups() -> None:
    rows = [HEADER, ["q1", "질문", "visual", "a.pdf\nb.pdf", "1,2;7", "", ""]]
    (q,) = questions_from_rows(rows)
    assert q.answers == (Answer("a.pdf", (1, 2)), Answer("b.pdf", (7,)))
    rows[1][4] = "1;2;3"
    with pytest.raises(QuestionError, match="묶음 수"):
        questions_from_rows(rows)


@pytest.mark.parametrize(
    ("row", "msg"),
    [
        (["q1", "질문", "모름", "a.pdf", "", "", ""], "유형"),
        (["q1", "질문", "no_term", "", "", "", ""], "정답 파일"),
        (["q1", "질문", "no_answer", "a.pdf", "", "", ""], "no_answer"),
        (["", "질문", "no_term", "a.pdf", "", "", ""], "id"),
    ],
)
def test_row_validation(row: list[str], msg: str) -> None:
    with pytest.raises(QuestionError, match=msg):
        questions_from_rows([HEADER, row])


def test_type_is_optional() -> None:
    a, b = questions_from_rows(
        [HEADER, ["q1", "질문", "", "a.pdf", "", "", ""], ["q2", "없는 질문", "", "", "", "", ""]]
    )
    assert (a.type, b.type) == ("unspecified", "no_answer")  # 정답까지 비면 자료 없음 문항


def test_duplicate_ids_rejected() -> None:
    row = ["q1", "질문", "no_answer", "", "", "", ""]
    with pytest.raises(QuestionError, match="중복"):
        questions_from_rows([HEADER, row, row])


# ───────── 지표 ─────────


def test_metrics() -> None:
    assert recall_at(["a", "b", "c"], {"c", "z"}, 2) == 0.0
    assert recall_at(["a", "b", "c"], {"c", "z"}, 3) == 0.5
    assert mrr_at(["a", "b", "c"], {"b"}, 10) == 0.5
    assert mrr_at(["a", "b", "c"], {"c"}, 2) == 0.0


def test_score_uses_distinct_docs_for_doc_metrics() -> None:
    pages = [("d1", 1), ("d1", 2), ("d1", 3), ("d1", 4), ("d1", 5), ("d2", 9)]
    s = score_question("q", "visual", pages, {"d2"}, {("d2", 9)})
    assert s.doc_recall5 == 1.0 and s.mrr10 == 0.5 and s.first_doc_rank == 2
    partial = score_question("q3", "visual", pages, {"d2", "d9"}, set())
    assert partial.doc_hit5 == 1.0 and partial.doc_recall5 == 0.5  # 하나만 찾아도 Hit
    assert s.page_recall5 == 0.0 and s.page_hit5 == 0.0  # 쪽 기준으로는 6번째
    multi = score_question("q4", "visual", pages, {"d1"}, {("d1", 2), ("d1", 77), ("d1", 78)})
    assert multi.page_hit5 == 1.0 and multi.page_recall5 == 1 / 3  # 정답 쪽이 많아도 Hit은 1
    no_pages = score_question("q2", "no_term", pages, {"d1"}, set())
    summ = summarize([s, no_pages])
    assert summ["all"].n == 2 and summ["all"].page_n == 1
    assert summ["visual"].doc_recall5 == 1.0 and summ["no_term"].page_recall5 is None
    assert summ["all"].page_hit5 == 0.0 and summ["no_term"].page_hit5 is None


# ───────── 평가 실행 ─────────


@pytest.fixture
def indexed(tmp_path: Path):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    tok = KoreanTokenizer()
    src = tmp_path / "원본"
    (src / "지침").mkdir(parents=True)
    make_text_pdf(
        src / "지침" / "보안 운영 지침.pdf",
        [
            [(10, "이 지침은 사내 전산 장비 운영 기준을 정한다.")],
            [(10, "ISMS 인증을 위해 접근 제어 정책을 수립하고 점검한다.")],
        ],
    )
    make_text_pdf(src / "회의록.pdf", [[(10, "다음 회의 일정과 참석자를 정리하였다.")]])
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    glossary = Glossary([Term("접근통제", synonyms=("접근 제어",))])
    yield conn, LocalSearchProvider(conn, load_lexical(conn, tok), glossary)
    conn.close()


def test_resolve_paths(indexed) -> None:
    conn, _ = indexed
    r = resolve_paths(conn, {"지침\\보안 운영 지침.pdf", "보안 운영 지침.pdf", "없음.pdf"})
    assert len(r.docs) == 2  # 정확한 경로 + 끝부분이 하나만 맞는 경로
    assert len(set(r.docs.values())) == 1
    assert r.status == {"없음.pdf": "not_found"}
    assert resolve_paths(conn, {"지침/보안 운영 지침.PDF"}).docs  # 구분자·대소문자 무시
    # 탐색기 '경로로 복사' 형식 (따옴표 + 전체 경로)
    root = conn.execute("SELECT source_root FROM files LIMIT 1").fetchone()[0]
    full = f'"{root}\\지침\\보안 운영 지침.pdf"'
    assert len(resolve_paths(conn, {full}).docs) == 1
    assert resolve_paths(conn, {'"Z:\\딴곳\\없음.pdf"'}).status


def test_run_eval_end_to_end(indexed) -> None:
    conn, provider = indexed
    questions = [
        Question("q1", "접근통제 정책", "exact_term", (Answer("지침\\보안 운영 지침.pdf", (2,)),)),
        Question("q2", "회의 참석자", "no_term", (Answer("회의록.pdf"),)),
        Question("q3", "자료에 없는 질문", "no_answer"),
        Question("q4", "무엇이든", "visual", (Answer("없음.pdf"),)),
    ]
    rep = run_eval(conn, provider, questions, "default")
    by_id = {s.id: s for s in rep.scores}
    assert by_id["q1"].doc_recall5 == 1.0 and by_id["q1"].page_recall5 == 1.0
    assert by_id["q1"].mrr10 == 1.0
    assert by_id["q2"].doc_recall5 == 1.0 and by_id["q2"].page_recall5 is None
    assert set(rep.skipped) == {"q3", "q4"}
    assert rep.unresolved == {"q4": ["not_found"]}
    assert rep.summary["all"].n == 2
    blob = json.dumps(rep.to_json(), ensure_ascii=False)
    assert "접근통제 정책" not in blob and "보안 운영 지침" not in blob  # 원문·경로 없음
    with pytest.raises(ValueError):
        run_eval(conn, provider, questions, "없는구성")
