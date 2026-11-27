"""표기 변형: 음절 규칙, 자료에 있는 표기만, 2음절 제외, 검색 반영(켜기/끄기), 사전 후보."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.domain.models import Glossary
from satsat.index import KoreanTokenizer, load_lexical
from satsat.ingest import process_pending, sync
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider
from satsat.search.provider import SearchRequest
from satsat.search.variants import (
    base_words,
    query_variants,
    spellings,
    syllable_alternatives,
    variant_pairs,
    words_in,
)
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage


def test_syllable_rules() -> None:
    assert "시" in syllable_alternatives("쉬") and "쉬" in syllable_alternatives("시")
    assert "커" in syllable_alternatives("캐") and "케" in syllable_alternatives("캐")
    assert "베" in syllable_alternatives("배") and "써" in syllable_alternatives("서")
    assert "주" in syllable_alternatives("쥬") and syllable_alternatives("a") == []
    assert "리프레시" in set(spellings("리프레쉬"))
    # 세↔시는 규칙에 없음, 재/제·개/게·새/세는 ㅐ/ㅔ 규칙에서 뺌 (한자어 뜻 갈림)
    assert "시" not in syllable_alternatives("세")
    assert "제" not in syllable_alternatives("재") and "개" not in syllable_alternatives("게")


def test_words_strip_particles() -> None:
    assert list(words_in("리프레시가 보인다")) == ["리프레시가", "리프레시", "보인다"]
    assert list(base_words("리프레시가 보인다")) == ["리프레시", "보인다"]


def test_query_variants_only_known_and_long_words() -> None:
    vocab = Counter({"리프레시": 3, "레이더": 2, "세트": 5, "베어링": 4})
    assert query_variants("리프레쉬 화면", vocab) == [("리프레쉬", "리프레시")]
    assert query_variants("래이더를 켬", vocab) == [("래이더", "레이더")]
    assert query_variants("시트의 상태", vocab) == []  # 조사를 떼면 2음절 → 하지 않음
    assert query_variants("커릭터", vocab) == []  # 자료에 없는 표기는 안 넣음
    assert query_variants("배어링", vocab) == [("배어링", "베어링")]
    # 질의 표기가 흔하고 다른 표기가 드물면 오타로 보고 안 넣음
    assert query_variants("캐릭터", Counter({"캐릭터": 300, "커릭터": 2})) == []
    assert query_variants("캐릭터", Counter({"캐릭터": 80, "커릭터": 7})) == [("캐릭터", "커릭터")]


def test_variant_pairs() -> None:
    vocab = Counter(
        {"레이더": 9, "래이더": 3, "커릭터": 1, "캐릭터": 4, "레이더가": 5, "래이더가": 2}
    )
    # 1번만 나온 표기는 제외, 조사가 붙은 형태(레이더가)는 뗀 형태로 이미 셈
    assert variant_pairs(vocab) == [("레이더", 9, "래이더", 3)]
    assert len(variant_pairs(vocab, min_count=1)) == 2


@pytest.fixture
def provider(tmp_path: Path):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(src / "합성 안내.pdf", [[(11, "화면 리프레시 주기는 장치 설정에서 바꾼다.")]])
    make_text_pdf(src / "다른 문서.pdf", [[(11, "회의 일정과 장소를 정리하였다.")]])
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    tok = KoreanTokenizer()
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    yield LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([]))
    conn.close()


def test_search_finds_other_spelling_and_can_be_turned_off(provider) -> None:
    q = provider.expand("리프레쉬 주기")
    assert q.variants == [("리프레쉬", "리프레시")]
    on = provider.search(SearchRequest("리프레쉬", k=5, vectors=False))
    assert on and on[0].title == "합성 안내"
    off = provider.search(SearchRequest("리프레쉬", k=5, vectors=False, variants=False))
    assert off == []  # 끄면 다른 표기로는 못 찾음 (평가 no-variants 구성)
    assert provider.expand("리프레쉬", use_variants=False).variants == []
