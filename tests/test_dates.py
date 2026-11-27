"""질의·문서 날짜 해석 (search/dates.py)."""

from __future__ import annotations

from datetime import date

from satsat.search.dates import Period, doc_period, match_level, query_period

TODAY = date(2026, 11, 27)


def test_query_period_explicit_and_relative() -> None:
    assert query_period("2024년 3월 산불 때 대피 인원", TODAY) == Period(2024, 3)
    assert query_period("2024.3. 회의 자료", TODAY) == Period(2024, 3)
    assert query_period("2023년 겨울철 대책", TODAY) == Period(2023, None)
    assert query_period("작년 여름철 대책", TODAY) == Period(2025, None)
    assert query_period("재작년 지진 복구계획", TODAY) == Period(2024, None)
    assert query_period("올해 7월 예산 집행", TODAY) == Period(2026, 7)
    assert query_period("접근 통제 정책", TODAY) is None
    assert query_period("12월 회의", TODAY) is None  # 연도 없는 월만은 해석하지 않음


def test_doc_period_from_name_then_head() -> None:
    assert doc_period("240715_호우 상황보고", "") == Period(2024, 7)
    assert doc_period("IMG_20230714_137055", "") == Period(2023, 7)
    assert doc_period("2025년 대피소 지정 현황", "") == Period(2025, None)
    assert doc_period("피해현황 집계", "피해 총괄 (2024. 3. 14. 18:00 기준)") == Period(2024, 3)
    assert doc_period("상황보고(최종보)", "제목\n2023-07-19 · 상황팀") == Period(2023, 7)
    assert doc_period("회의록", "다음 회의 일정") is None


def test_match_level() -> None:
    want = Period(2024, 3)
    assert match_level(Period(2024, 3), want) == 2
    assert match_level(Period(2024, 8), want) == 1
    assert match_level(Period(2023, 3), want) == 0
    assert match_level(None, want) == 0
    assert match_level(Period(2024, 3), Period(2024)) == 1
