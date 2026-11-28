"""search 테스트: RRF, 용어 사전 확장, 로컬 검색(쪽 단위 묶기, 제목 결합, 필터, 발췌)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.domain.models import Glossary, Term
from satsat.index import KoreanTokenizer, load_lexical
from satsat.ingest import process_pending, sync
from satsat.pipeline import make_handler
from satsat.search import (
    RELATED_WEIGHT,
    SYNONYM_WEIGHT,
    LocalSearchProvider,
    QueryExpander,
    SearchRequest,
    rrf,
)
from satsat.search.dates import Period
from satsat.search.provider import wants_all, wants_image
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

_KEY = InMemoryKeyProvider()

# 합성 사전 (분야와 무관한 일반 용어)
GLOSSARY = Glossary(
    [
        Term(
            "정보보호관리체계",
            synonyms=("보안관리체계",),
            en=("information security management system",),
            abbr=("ISMS",),
            related=("위험평가",),
        ),
        Term("접근통제", synonyms=("접근 제어",), en=("access control",), abbr=("AC",)),
        Term("정보보호", synonyms=("정보 보안",)),
    ]
)


@pytest.fixture(scope="module")
def tok() -> KoreanTokenizer:
    return KoreanTokenizer()


# ───────── RRF ─────────


def test_rrf_rank_only_and_weights() -> None:
    fused = dict(rrf([["a", "b", "c"], ["c", "a"]]))
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert fused["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert fused["b"] == pytest.approx(1 / 62)
    order = [k for k, _ in rrf([["a", "b"], ["b"]], weights=[1.0, 0.0])]
    assert order == ["a", "b"]


def test_rrf_duplicates_and_ties() -> None:
    assert dict(rrf([["a", "a", "b"]]))["a"] == pytest.approx(1 / 61)
    assert [k for k, _ in rrf([["x"], ["y"]])] == ["x", "y"]  # 동점은 먼저 나온 것
    with pytest.raises(ValueError):
        rrf([["a"]], weights=[1.0, 1.0])


# ───────── 질의 확장 ─────────


def test_expand_synonyms_and_related(tok) -> None:
    q = QueryExpander(GLOSSARY, tok).expand("보안관리체계 인증 절차")
    assert [m.canonical for m in q.matches] == ["정보보호관리체계"]
    assert q.weights["인증"] == 1.0
    assert q.weights["isms"] == SYNONYM_WEIGHT
    assert q.weights["정보보호관리체계"] == SYNONYM_WEIGHT
    assert q.weights["위험평가"] == RELATED_WEIGHT
    assert "isms" in q.added and "인증" not in q.added


def test_expand_weights_take_max_not_sum(tok) -> None:
    q = QueryExpander(GLOSSARY, tok).expand("정보보호관리체계")
    assert q.weights["정보보호관리체계"] == 1.0  # 원래 질의 토큰은 확장으로 낮아지지 않음
    assert max(q.weights.values()) == 1.0


def test_expand_ignores_spacing_and_prefers_longest(tok) -> None:
    ex = QueryExpander(GLOSSARY, tok)
    names = [m.canonical for m in ex.find_terms("정보보호 관리체계 도입")]
    assert names == ["정보보호관리체계"]  # 안에 든 '정보보호'는 따로 잡지 않음
    assert [m.canonical for m in ex.find_terms("정보보호 교육")] == ["정보보호"]


def test_expand_ascii_needs_word_boundary(tok) -> None:
    ex = QueryExpander(GLOSSARY, tok)
    assert ex.find_terms("AC 정책") and ex.find_terms("isms 심사")
    assert not ex.find_terms("ACME 장비")  # 'AC'가 다른 낱말 속에 있으면 아님
    assert [m.canonical for m in ex.find_terms("Access  Control 설정")] == ["접근통제"]


def test_empty_glossary_is_plain_query(tok) -> None:
    q = QueryExpander(Glossary([]), tok).expand("접근 제어 정책")
    assert not q.matches and set(q.weights.values()) == {1.0}


# ───────── 로컬 검색 ─────────


@pytest.fixture
def provider(tmp_path: Path, tok):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(
        src / "보안 운영 지침.pdf",
        [
            [(16, "제1장 개요"), (10, "이 지침은 사내 전산 장비 운영 기준을 정한다.")],
            [(16, "제2장 통제"), (10, "ISMS 인증을 위해 접근 제어 정책을 수립하고 점검한다.")],
            [(16, "제3장 기록"), (10, "접근 기록은 일 년간 보관하며 분기마다 검토한다.")],
        ],
    )
    make_text_pdf(src / "접근통제 가이드.pdf", [[(10, "계정 발급과 권한 회수 절차를 설명한다.")]])
    make_text_pdf(src / "회의록.pdf", [[(10, "다음 회의 일정과 참석자를 정리하였다.")]])
    storage = Storage(tmp_path / "data", _KEY, require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    p = LocalSearchProvider(conn, load_lexical(conn, tok), GLOSSARY)
    yield p
    conn.close()


def test_glossary_expansion_finds_page_with_other_spelling(provider) -> None:
    hits = provider.search(SearchRequest("ISMS 접근통제"))
    top = hits[0]
    assert top.title == "보안 운영 지침" and top.page_no == 2
    assert "접근 제어" in top.snippet
    assert len(top.doc_id) == 64 and top.source_db == "local" and top.rank == 1
    assert len(top.image_ids) == 2 and all(top.image_ids)
    assert top.origin_ref.startswith("file:")
    # 사전 없이도 원래 표기로는 찾는다
    plain = provider.search(SearchRequest("접근 제어 정책", expand=False))
    assert (plain[0].title, plain[0].page_no) == ("보안 운영 지침", 2)


def test_title_match_surfaces_doc_without_body_match(provider) -> None:
    hits = provider.search(SearchRequest("접근통제"))
    titles = {h.title for h in hits}
    assert "접근통제 가이드" in titles  # 본문엔 없고 파일 이름에만 있음
    guide = next(h for h in hits if h.title == "접근통제 가이드")
    assert guide.page_no == 1 and guide.snippet  # 본문 청크가 없으면 쪽 원문 발췌


def test_wants_image_words() -> None:
    assert wants_image("카톡으로 받은 보고서 사진") and wants_image("현장 Photo")
    assert not wants_image("접근 통제 정책")


def test_image_intent_lifts_image_files_only_for_photo_queries(provider) -> None:
    hits = provider.search(SearchRequest("접근 기록 정책 사진", k=10, image_intent=False))
    assert len({h.doc_id for h in hits}) >= 2
    best: dict[str, int] = {}
    for h in hits:
        best.setdefault(h.doc_id, h.rank)
    last = max(best, key=best.__getitem__)  # 가장 아래에 있는 문서를 '이미지 파일'로 표시
    provider.image_docs = {last}
    try:
        on = provider.search(SearchRequest("접근 기록 정책 사진", k=10))
        rank_on = min(h.rank for h in on if h.doc_id == last)
        rank_off = min(h.rank for h in hits if h.doc_id == last)
        assert rank_on < rank_off  # 사진 질의 → 이미지 파일이 올라감
        # '사진' 낱말이 없으면 순위 그대로
        plain_on = provider.search(SearchRequest("접근 기록 정책", k=10))
        plain_off = provider.search(SearchRequest("접근 기록 정책", k=10, image_intent=False))
        assert [(h.doc_id, h.page_no) for h in plain_on] == [
            (h.doc_id, h.page_no) for h in plain_off
        ]
    finally:
        provider.image_docs = set()


def test_date_demotes_other_year_docs_only(provider) -> None:
    """질의 연도와 확실히 다른 연도의 문서는 내려가고, 날짜를 모르는 문서는 그대로."""
    base = provider.search(SearchRequest("접근 기록 정책", k=10))
    first = base[0].doc_id
    others = [h.doc_id for h in base if h.doc_id != first]
    assert others
    provider._periods = {first: Period(2023), others[0]: Period(2024)}
    try:
        on = provider.search(SearchRequest("2024년 접근 기록 정책", k=10))
        off = provider.search(
            SearchRequest("2024년 접근 기록 정책", k=10, date_intent=False, date_demote=False)
        )
        rank = {h.doc_id: h.rank for h in reversed(on)}
        rank_off = {h.doc_id: h.rank for h in reversed(off)}
        assert rank[first] > rank_off[first]  # 2023년 문서는 내려감
        assert rank[others[0]] <= rank_off[others[0]]  # 2024년 문서는 같거나 올라감
    finally:
        provider._periods = None


class _FakeReranker:
    """'회의록'이 든 글만 관련 높다고 보는 가짜 재정렬 모델."""

    model_id = "fake"

    def score(self, query: str, docs) -> list[float]:  # noqa: ANN001
        return [0.9 if "회의" in d else 0.01 for d in docs]


def test_rerank_mixes_order_and_marks_scores(provider) -> None:
    base = provider.search(SearchRequest("접근 기록 정책 회의 일정", k=10))
    provider.reranker = _FakeReranker()
    try:
        on = provider.search(SearchRequest("접근 기록 정책 회의 일정", k=10))
        assert all(h.rerank_score is not None for h in on)
        meeting = next(h for h in on if h.title == "회의록")
        assert meeting.rerank_score == 0.9
        rank_base = next(h.rank for h in base if h.title == "회의록")
        assert meeting.rank <= rank_base  # 재정렬 점수가 높은 문서는 같거나 위로
        cut = provider.search(SearchRequest("접근 기록 정책 회의 일정", k=10, rerank_min=0.05))
        assert {h.title for h in cut} == {"회의록"}  # 기준 미만은 빠짐
        off = provider.search(SearchRequest("접근 기록 정책 회의 일정", k=10, rerank=False))
        assert [(h.doc_id, h.page_no) for h in off] == [(h.doc_id, h.page_no) for h in base]
    finally:
        provider.reranker = None


def test_wants_all_words() -> None:
    assert wants_all("하늬강 범람 관련 자료 전부") and wants_all("대설 때 만든 문서 다 보여줘")
    assert not wants_all("하늬강 범람 이재민 몇 명")


def test_folder_names_find_files_only_for_find_all_queries(tmp_path: Path, tok) -> None:
    """폴더 이름에만 단서가 있는 파일: '전부' 질의에서만 폴더 이름으로 올라온다."""
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    (src / "정보보호 감사 2024" / "첨부").mkdir(parents=True)
    make_text_pdf(src / "정보보호 감사 2024" / "감사 결과.pdf", [[(10, "정보보호 감사 결과 요약")]])
    make_text_pdf(src / "정보보호 감사 2024" / "첨부" / "scan_0001.pdf", [[(10, "서명 날인")]])
    make_text_pdf(src / "회의록.pdf", [[(10, "다음 회의 일정")]])
    storage = Storage(tmp_path / "data", _KEY, require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    p = LocalSearchProvider(conn, load_lexical(conn, tok), GLOSSARY)
    all_titles = {h.title for h in p.search(SearchRequest("정보보호 감사 관련 자료 전부", k=10))}
    assert "scan_0001" in all_titles  # 이름·본문에 없어도 폴더 이름으로
    off = {h.title for h in p.search(SearchRequest("정보보호 감사 관련 자료 전부", folders=False))}
    assert "scan_0001" not in off
    conn.close()


def test_results_are_pages_unique_and_ranked(provider) -> None:
    hits = provider.search(SearchRequest("접근 기록 정책 점검", k=10))
    keys = [(h.doc_id, h.page_no) for h in hits]
    assert len(keys) == len(set(keys))
    assert [h.rank for h in hits] == list(range(1, len(hits) + 1))
    assert all(a.score >= b.score for a, b in zip(hits, hits[1:], strict=False))
    assert "회의록" not in {h.title for h in hits}


def test_doc_filter_and_empty_query(provider) -> None:
    hits = provider.search(SearchRequest("접근통제"))
    guide = next(h for h in hits if h.title == "접근통제 가이드").doc_id
    only = provider.search(SearchRequest("접근 제어 정책", doc_ids=frozenset({guide})))
    assert {h.doc_id for h in only} <= {guide}
    assert provider.search(SearchRequest("의 을 를")) == []
