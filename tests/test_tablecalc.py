"""표 직접 계산 (answer/tablecalc.py) — 합성 행으로."""

from __future__ import annotations

from satsat.answer.tablecalc import _calc_doc, _norm, wants_calc

ROWS = [
    (f"{m}월", m, [("사업", "상황실 운영"), ("예산", "100"), ("집행", str(10 * m))])
    for m in range(1, 4)
] + [
    (f"{m}월", m, [("사업", "교육·홍보"), ("예산", "50"), ("집행", "1,000")]) for m in range(1, 4)
] + [("3월", 3, [("사업", "합계"), ("예산", "450"), ("집행", "3060")])]  # fmt: skip


def test_sums_matching_row_and_column_across_sheets() -> None:
    c = _calc_doc("sha", ROWS, _norm("상황실 운영 집행액 합계"), "예산 집행 내역")
    assert c is not None
    assert (c.label, c.column, c.total) == ("상황실 운영", "집행", 60.0)
    assert [s for s, _ in c.parts] == ["1월", "2월", "3월"] and c.page_no == 1
    assert "합계 60" in c.text() and "1월~3월" in c.text()
    # 쉼표 숫자, 합계 행은 행 이름으로 고르지 않음
    c2 = _calc_doc("sha", ROWS, _norm("교육·홍보 집행 총액"), "")
    assert c2 is not None and c2.total == 3000.0


def test_no_calc_without_row_or_column_in_question() -> None:
    assert _calc_doc("sha", ROWS, _norm("집행액 합계"), "") is None  # 행 이름 없음
    assert _calc_doc("sha", ROWS, _norm("상황실 운영 합계"), "") is None  # 숫자 열 이름 없음
    assert _calc_doc("sha", ROWS, _norm("합계 집행"), "") is None  # '합계' 행만으로는 계산 안 함


def test_wants_calc_words() -> None:
    assert wants_calc("작년 재난문자 전체 몇 건") and wants_calc("집행액 합계")
    assert not wants_calc("3월 상황실 운영 집행액")
