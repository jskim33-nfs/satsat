"""벡터 색인 테스트: 암호화 저장, 증분·버전·재추출, 하이브리드 검색, 외부 연결 0건(PRD 11)."""

from __future__ import annotations

import socket
from pathlib import Path

import numpy as np
import pytest
from tests.fakes import ConceptEmbedder, FakeOllama
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.domain.models import Glossary
from satsat.extract import extract_job
from satsat.index import KoreanTokenizer, load_lexical
from satsat.index.vectors import load_vectors, update_vectors
from satsat.ingest import process_pending, sync
from satsat.models import OllamaClient, OllamaEmbedder
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider, SearchRequest
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

KEY = "fake"


@pytest.fixture(scope="module")
def tok() -> KoreanTokenizer:
    return KoreanTokenizer()


@pytest.fixture
def env(tmp_path: Path, tok):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(
        src / "업무 안내.pdf",
        [
            [(10, "사내 자동차 운행 일지는 매일 작성하고 주행 거리를 적는다.")],
            [(10, "구내식당 요리 위생 점검은 매주 실시한다.")],
        ],
    )
    make_text_pdf(src / "총무 규정.pdf", [[(10, "임대 계약 갱신은 만료 한 달 전에 검토한다.")]])
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    yield storage, conn
    conn.close()


def test_vectors_stored_encrypted_and_incremental(env) -> None:
    storage, conn = env
    emb = ConceptEmbedder()
    assert update_vectors(storage, conn, emb, KEY) == 2
    assert update_vectors(storage, conn, emb, KEY) == 0  # 그대로면 다시 안 함
    rows = conn.execute("SELECT blob_id, n, dim FROM doc_vectors").fetchall()
    assert len(rows) == 2 and all(r[2] == emb.dim for r in rows)
    for blob_id, _, _ in rows:
        raw = next(storage.data_dir.glob(f"blobs/*/{blob_id}.bin")).read_bytes()
        assert b"PK" not in raw[:4] and b"vecs" not in raw  # npz 평문 아님


def test_version_change_reembeds_and_drops_old_blob(env) -> None:
    storage, conn = env
    update_vectors(storage, conn, ConceptEmbedder("v1"), KEY)
    old = {r[0] for r in conn.execute("SELECT blob_id FROM doc_vectors")}
    v2 = ConceptEmbedder("v2")
    stale = load_vectors(storage, conn, KEY, v2)
    assert len(stale) == 0 and stale.stale_docs == 2  # 다른 버전 벡터는 쓰지 않음
    assert update_vectors(storage, conn, v2, KEY) == 2
    new = {r[0] for r in conn.execute("SELECT blob_id FROM doc_vectors")}
    assert not old & new and not any(storage.blobs.exists(b) for b in old)


def test_reextract_changes_signature(env) -> None:
    storage, conn = env
    emb = ConceptEmbedder()
    update_vectors(storage, conn, emb, KEY)
    sha = conn.execute("SELECT sha256 FROM chunks LIMIT 1").fetchone()[0]
    conn.execute("DELETE FROM extractions WHERE sha256=?", (sha,))
    conn.commit()
    extract_job(storage, conn, sha)  # 같은 내용으로 재추출 (id는 바뀌거나 재사용될 수 있음)
    assert update_vectors(storage, conn, emb, KEY) <= 1
    assert update_vectors(storage, conn, emb, KEY) == 0
    # id는 그대로인데 본문이 바뀌면(삭제된 id 재사용) 반드시 다시 임베딩
    conn.execute("UPDATE chunks SET text = text || ' 추가' WHERE sha256=?", (sha,))
    conn.commit()
    assert update_vectors(storage, conn, emb, KEY) == 1


def test_vector_search_and_doc_filter(env) -> None:
    storage, conn = env
    emb = ConceptEmbedder()
    update_vectors(storage, conn, emb, KEY)
    vi = load_vectors(storage, conn, KEY, emb)
    hits = vi.search(emb.embed_query("차량"), k=3)
    assert hits[0].page_no == 1 and hits[0].score > hits[-1].score
    other = {h.sha256 for h in hits} - {hits[0].sha256}
    only = vi.search(emb.embed_query("차량"), k=3, shas=other)
    assert {h.sha256 for h in only} <= other
    assert vi.matrix.dtype == np.float32 and len(vi) == len(vi.page_nos)


def test_hybrid_finds_page_without_keyword_overlap(env, tok) -> None:
    storage, conn = env
    emb = ConceptEmbedder()
    update_vectors(storage, conn, emb, KEY)
    lex = load_lexical(conn, tok)
    vi = load_vectors(storage, conn, KEY, emb)
    p = LocalSearchProvider(conn, lex, Glossary([]), vectors=vi, embedder=emb)
    assert p.search(SearchRequest("승용차 관리", vectors=False)) == []  # 키워드로는 못 찾음
    top = p.search(SearchRequest("승용차 관리"))[0]
    assert (top.title, top.page_no) == ("업무 안내", 1)
    assert "자동차" in top.snippet
    vec_only = p.search(SearchRequest("조리", lexical=False))
    assert (vec_only[0].title, vec_only[0].page_no) == ("업무 안내", 2)
    with pytest.raises(ValueError):
        LocalSearchProvider(conn, lex, Glossary([]), vectors=vi)


def test_no_outbound_connections_with_local_models(env, tok, monkeypatch) -> None:
    """PRD 완료 기준 11: 외부 어댑터가 꺼진 상태에서 색인·검색 중 루프백 외 연결 0건."""
    storage, conn = env
    seen: list[str] = []
    real_connect = socket.socket.connect

    def spy(self, address):  # noqa: ANN001
        seen.append(address[0] if isinstance(address, tuple) else str(address))
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", spy)
    with FakeOllama() as srv:
        emb = OllamaEmbedder("bge-m3", client=OllamaClient(srv.url))
        update_vectors(storage, conn, emb, "bge-m3")
        vi = load_vectors(storage, conn, "bge-m3", emb)
        lex = load_lexical(conn, tok)
        p = LocalSearchProvider(conn, lex, Glossary([]), vectors=vi, embedder=emb)
        assert p.search(SearchRequest("자동차 운행"))
    assert seen and set(seen) <= {"127.0.0.1", "::1"}
