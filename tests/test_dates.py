"""질의·문서 날짜 해석 (search/dates.py)."""

from __future__ import annotations

from datetime import date

from satsat.search.dates import DocDate, Period, doc_date, doc_period, match_level, query_period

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


def test_doc_date_day_precision_and_source() -> None:
    """D-46: 일까지·출처와 함께. 아는 만큼만(월·일 없으면 비움)."""
    d = doc_date("251105_화학물질 누출 상황보고(최종보)", "")
    assert d == DocDate(2025, 11, 5, "title") and d.iso == "2025-11-05"
    assert doc_date("IMG_20230714_137055", "").iso == "2023-07-14"
    assert doc_date("2025년 대피소 지정 현황", "") == DocDate(2025, None, None, "title")
    assert doc_date("2025년 대피소 지정 현황", "").iso == "2025"
    body = doc_date("피해현황 집계", "피해 총괄 (2024. 3. 14. 18:00 기준)")
    assert body == DocDate(2024, 3, 14, "body") and body.iso == "2024-03-14"
    assert doc_date("상황보고(최종보)", "제목\n2023-07-19 · 상황팀").iso == "2023-07-19"
    assert doc_date("상황보고", "보고 일시: 2026년 11월 27일 09:00").iso == "2026-11-27"
    assert doc_date("대책", "2024년 3월 기준 현황").iso == "2024-03"  # 일 없음
    assert doc_date("대책", "2024년 3월 5개 시군 점검").iso == "2024-03"  # 5개는 일이 아님
    assert doc_date("대책", "2024. 2. 30. 기준").iso == "2024-02"  # 없는 날은 버림
    assert doc_date("회의록", "다음 회의 일정") is None


def test_doc_period_unchanged_by_doc_date() -> None:
    """검색 순위에 쓰는 연·월은 doc_date와 같은 문서를 같은 달로 본다."""
    cases = [("240715_호우 상황보고", ""), ("피해현황 집계", "총괄 (2024. 3. 14. 기준)"),
             ("2025년 대피소", ""), ("회의록", "일정")]  # fmt: skip
    for title, head in cases:
        d = doc_date(title, head)
        assert doc_period(title, head) == (d.period if d else None)


def test_match_level() -> None:
    want = Period(2024, 3)
    assert match_level(Period(2024, 3), want) == 2
    assert match_level(Period(2024, 8), want) == 1
    assert match_level(Period(2023, 3), want) == 0
    assert match_level(None, want) == 0
    assert match_level(Period(2024, 3), Period(2024)) == 1
