"""index 테스트: 형태소 토큰, BM25 계산, 토큰 캐시·증분, 살아 있는 문서만 색인, 제목 색인."""

from __future__ import annotations

import math
import random
from collections import Counter
from pathlib import Path

import pytest
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.index import Bm25Index, KoreanTokenizer, load_lexical, update_tokens
from satsat.ingest import process_pending, sync
from satsat.pipeline import make_handler
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

needs_font = pytest.mark.skipif(FONT_PATH is None, reason="한글 글꼴 없음")


@pytest.fixture(scope="module")
def tok() -> KoreanTokenizer:
    return KoreanTokenizer()


# ───────── 토큰 ─────────


def test_compound_pieces_bridge_spacing(tok: KoreanTokenizer) -> None:
    glued = set(tok.tokenize("리튬이온배터리 열폭주"))
    spaced = set(tok.tokenize("리튬이온 배터리의 열 폭주"))
    assert {"리튬이온배터리", "리튬이온", "이온배터리", "열폭주"} <= glued
    assert {"리튬", "이온", "배터리", "리튬이온"} <= spaced
    assert "배터리열" not in glued  # 공백을 사이에 둔 명사는 잇지 않음


def test_underscored_file_names_split_into_words(tok: KoreanTokenizer) -> None:
    """밑줄로 이은 파일 이름은 한 덩어리로 분석돼 낱말이 안 나뉨 → 밑줄을 띄어쓰기로."""
    from satsat.index.lexical import title_text

    name = "화재사고_월별통계_가상시"  # 합성 엑셀 이름. 앞뒤 낱말에 따라 덩어리가 된다
    assert "통계" not in tok.tokenize(name)
    assert "통계" in tok.tokenize(title_text(name))


def test_particles_dropped_and_latin_lowercased(tok: KoreanTokenizer) -> None:
    tokens = tok.tokenize("전기적 용융흔의 단면을 관찰한다. RVR 구조")
    assert "용융흔" in tokens and "rvr" in tokens
    assert not {"의", "을", "한다", "RVR"} & set(tokens)


def test_full_width_normalized(tok: KoreanTokenizer) -> None:
    assert "lpg" in tok.tokenize("ＬＰＧ 용기")


def test_tokenize_many_matches_single(tok: KoreanTokenizer) -> None:
    texts = ["가스 누출 감지", "부탄캔 파열", ""]
    assert list(tok.tokenize_many(texts)) == [tok.tokenize(t) for t in texts]


# ───────── BM25 ─────────


def _reference_bm25(docs: list[list[str]], query: list[str], k1=1.2, b=0.75) -> list[float]:
    n = len(docs)
    avg = sum(map(len, docs)) / n
    out = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for q in set(query):
            df = sum(q in x for x in docs)
            if not df or not tf[q]:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            s += idf * tf[q] * (k1 + 1) / (tf[q] + k1 * (1 - b + b * len(d) / avg))
        out.append(s)
    return out


def test_bm25_matches_reference() -> None:
    rng = random.Random(7)
    vocab = [f"w{i}" for i in range(30)]
    docs = [[rng.choice(vocab) for _ in range(rng.randint(3, 40))] for _ in range(60)]
    idx = Bm25Index.build(enumerate(docs))
    query = ["w1", "w5", "w9"]
    ref = _reference_bm25(docs, query)
    hits = idx.search(query, k=60)
    for h in hits:
        assert h.score == pytest.approx(ref[h.key])
    expected = sorted((i for i, s in enumerate(ref) if s > 0), key=lambda i: -ref[i])
    assert [h.key for h in hits][:5] == expected[:5]


def test_bm25_is_or_not_and() -> None:
    # 기존 검색기의 문제: 질의어를 전부 포함해야 결과가 나옴(AND). BM25는 일부만 맞아도 순위에 든다.
    idx = Bm25Index.build([(1, ["가스", "누출"]), (2, ["가스", "폭발", "압력"]), (3, ["전기"])])
    assert {h.key for h in idx.search(["가스", "폭발", "없는말"])} == {1, 2}


def test_bm25_weights_and_filter() -> None:
    idx = Bm25Index.build([(1, ["a"]), (2, ["b"])])
    assert idx.search({"a": 1.0, "b": 0.3})[0].key == 1
    assert idx.search({"a": 0.3, "b": 1.0})[0].key == 2
    assert [h.key for h in idx.search(["a", "b"], allowed={2})] == [2]
    assert Bm25Index().search(["a"]) == []


# ───────── 색인 (암호화 DB, 증분) ─────────

_KEY = InMemoryKeyProvider()


@pytest.fixture
def storage(tmp_path: Path) -> Storage:
    return Storage(tmp_path / "data", _KEY, require_encrypted_workdir=False)


@pytest.fixture
def conn(storage: Storage):
    c = storage.connect()
    yield c
    c.close()


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(
        src / "배터리 열폭주 교육.pdf",
        [
            [(16, "제1장 개요"), (10, "리튬이온배터리는 과충전 시 열폭주가 발생할 수 있다.")],
            [(16, "제2장 가스"), (10, "열폭주 시 발생 가스는 일산화탄소와 수소 등이다.")],
        ],
    )
    make_text_pdf(src / "전기화재 감식.pdf", [[(10, "전기적 용융흔의 단면을 관찰하여 판단한다.")]])
    return src


def _index(storage, conn, src: Path, tok: KoreanTokenizer):
    sync(conn, (src,))
    report = process_pending(conn, make_handler(storage, conn, tokenizer=tok))
    assert report.failed == 0
    return load_lexical(conn, tok)


@needs_font
def test_search_finds_page(storage, conn, corpus: Path, tok) -> None:
    lex = _index(storage, conn, corpus, tok)
    hits = lex.search_chunks(lex.query_tokens("열폭주 때 나오는 가스"))
    assert hits[0].page_no == 2
    titles = {s: t for s, t in conn.execute("SELECT sha256, rel_path FROM files")}
    assert titles[hits[0].sha256] == "배터리 열폭주 교육.pdf"
    # 제목 경로도 색인 대상 ("제2장 가스")
    assert lex.search_chunks(["가스"])[0].page_no == 2
    # 파일 이름 색인
    top = lex.search_titles(lex.query_tokens("전기화재"))[0]
    assert titles[top.sha256] == "전기화재 감식.pdf"
    info = conn.execute("SELECT model_name, model_version, doc_count FROM index_info").fetchone()
    assert info == ("kiwi", tok.version, 2)


@needs_font
def test_tokens_cached_and_incremental(storage, conn, corpus: Path, tok) -> None:
    _index(storage, conn, corpus, tok)
    assert update_tokens(conn, tok) == 0  # 이미 모두 분석됨
    make_text_pdf(corpus / "새 자료.pdf", [[(10, "가스 누출 감지기 설치 기준")]])
    sync(conn, (corpus,))
    before = conn.execute("SELECT COUNT(*) FROM chunk_tokens").fetchone()[0]
    process_pending(conn, make_handler(storage, conn, tokenizer=tok))
    after = conn.execute("SELECT COUNT(*) FROM chunk_tokens").fetchone()[0]
    assert after - before == 1  # 새 파일의 청크만 분석 (PRD 완료 기준 3)


@needs_font
def test_deleted_documents_leave_index(storage, conn, corpus: Path, tok) -> None:
    lex = _index(storage, conn, corpus, tok)
    assert lex.search_chunks(["용융흔"])
    (corpus / "전기화재 감식.pdf").unlink()
    sync(conn, (corpus,))
    lex = load_lexical(conn, tok)
    assert lex.search_chunks(["용융흔"]) == []
    assert lex.search_titles(["전기화재"]) == []


@needs_font
def test_reextract_drops_stale_tokens(storage, conn, corpus: Path, tok) -> None:
    _index(storage, conn, corpus, tok)
    n_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    with conn:  # 재추출: 청크를 지우면 토큰도 외래 키로 지워진다
        conn.execute("DELETE FROM chunks")
    assert conn.execute("SELECT COUNT(*) FROM chunk_tokens").fetchone()[0] == 0
    assert n_chunks > 0


@needs_font
def test_doc_filter(storage, conn, corpus: Path, tok) -> None:
    lex = _index(storage, conn, corpus, tok)
    shas = {s for s, r in conn.execute("SELECT sha256, rel_path FROM files") if "전기" in r}
    hits = lex.search_chunks(["가스", "용융흔"], shas=shas)
    assert hits and {h.sha256 for h in hits} == shas
