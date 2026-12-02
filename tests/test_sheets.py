"""엑셀 행 단위 청크: 머리글 찾기, 표 제목, 쪽 나눔 → 쪽 번호, 행 묶음."""

from __future__ import annotations

from satsat.extract.sheets import CHUNK_TYPE, SUMMARY_TYPE, find_header, sheet_chunks

SHEET = {
    "name": "물성",
    "start_page": 3,
    "pages": 2,
    "first_row": 1,
    "breaks": [8],  # 8행부터 다음 쪽
    "rows": [
        ["합성 물질 물성표", "", ""],
        ["", "", ""],
        ["물질명", "인화점(℃)", "폭발하한(vol%)"],
        ["가상물질A", "-20", "2.5"],
        ["가상물질B", "4", "1.1"],
        ["", "", ""],
        ["가상물질C", "11", "6"],
        ["가상물질D", "13", "3.3"],
        ["가상물질E", "", "1.4", "비고 메모"],
    ],
}


def test_find_header_skips_title_and_numbers() -> None:
    assert find_header(SHEET["rows"]) == 2
    assert find_header([["1", "2", "3"], ["4", "5", "6"]]) is None


def test_table_summary_chunk() -> None:
    summary = sheet_chunks([SHEET], start_seq=10, title="합성 물성 자료")[0]
    assert summary.chunk_type == SUMMARY_TYPE and summary.seq == 10 and summary.page_no == 3
    lines = summary.text.splitlines()
    assert lines[0] == "합성 물성 자료 · 시트 물성 표"
    assert lines[1] == "열: 물질명, 인화점(℃), 폭발하한(vol%)"
    assert lines[2] == "행 5개: 가상물질A, 가상물질B, 가상물질C, 가상물질D, 가상물질E"


def test_rows_become_header_value_chunks_on_right_page() -> None:
    chunks = [c for c in sheet_chunks([SHEET], start_seq=10) if c.chunk_type == CHUNK_TYPE]
    assert chunks[0].heading_path == "물성 > 합성 물질 물성표"
    assert chunks[0].seq == 11  # 앞에 표 요약 조각
    assert (
        chunks[0].text.splitlines()[0] == "물질명: 가상물질A · 인화점(℃): -20 · 폭발하한(vol%): 2.5"
    )
    by_page: dict[int, str] = {}
    for c in chunks:
        by_page[c.page_no] = by_page.get(c.page_no, "") + c.text + "\n"
    assert len(chunks) == 5  # 한 행 = 한 청크
    assert "가상물질C" in by_page[3] and "가상물질D" in by_page[4]  # 8행부터 다음 쪽
    assert "비고 메모" in by_page[4]  # 머리글 없는 칸 값도 남김
    assert "가상물질E" in by_page[4] and "인화점(℃): ·" not in by_page[4]  # 빈 칸은 생략


def test_sheet_without_header_is_skipped() -> None:
    assert sheet_chunks([{"name": "x", "rows": [["1", "2"], ["3", "4"]]}]) == []


WIDE = {  # 열이 넓어 옆 쪽으로 넘어감: 1쪽 이름 열, 2쪽 값 열 (가로 나눔 없음)
    "name": "물성",
    "start_page": 1,
    "pages": 2,
    "first_row": 1,
    "breaks": [],
    "rows": [
        ["물질명", "영문명", "인화점(℃)"],
        ["가상물질A", "Virtual-A", "-20"],
        ["가상물질B", "Virtual-B", "4"],
    ],
}


def test_wide_sheet_row_goes_to_page_with_values() -> None:
    texts = {1: "물질명\n가상물질A\n가상물질B", 2: "영문명 인화점(℃)\nVirtual-A -20\nVirtual-B 4"}
    rows = [c for c in sheet_chunks([WIDE], page_texts=texts) if c.chunk_type == CHUNK_TYPE]
    assert [c.page_no for c in rows] == [2, 2]
    # 쪽 글을 모르면 예전처럼 첫 열 묶음 쪽
    rows = [c for c in sheet_chunks([WIDE]) if c.chunk_type == CHUNK_TYPE]
    assert [c.page_no for c in rows] == [1, 1]


def test_row_split_sheet_keeps_row_page() -> None:
    """가로 나눔만 있는 표(쪽 수 = 행 묶음 수)는 쪽 글이 있어도 계산한 쪽 그대로."""
    texts = {3: "가상물질A -20", 4: "가상물질A 11 가상물질C 6 가상물질D"}
    rows = [c for c in sheet_chunks([SHEET], page_texts=texts) if c.chunk_type == CHUNK_TYPE]
    assert rows[0].page_no == 3 and rows[-1].page_no == 4
