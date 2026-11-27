"""그림 설명 테스트: 대상 쪽(배경 제외), 설명 → 'figure' 청크, '없음', 이어서 하기, 재추출 복원."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image

from satsat.extract import extract_job
from satsat.extract.figures import CHUNK_TYPE, clean, describe_pages, figure_pages
from satsat.ingest import process_pending, sync
from satsat.models.base import ModelError, ModelResult
from satsat.pipeline import make_handler
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

DESC = "현장 사진: 그을린 전선 피복과 녹은 구리 끝이 보인다."


@dataclass
class FakeVlm:
    replies: list[str]
    model_id: str = "fake:vlm"
    is_external: bool = False
    calls: list = field(default_factory=list)

    def generate(self, messages, *, images=None, schema=None) -> ModelResult:
        self.calls.append(len(images or []))
        return ModelResult(self.replies[(len(self.calls) - 1) % len(self.replies)], self.model_id)


@pytest.fixture
def env(tmp_path: Path):
    src = tmp_path / "원본"
    src.mkdir()
    for name, color in (("현장사진1.png", "orange"), ("현장사진2.png", "gray")):
        Image.new("RGB", (400, 300), color).save(src / name)
    # 쪽 전체를 덮는 이미지 하나뿐인 PDF → 배경으로 보고 대상 아님
    Image.new("RGB", (600, 800), "white").save(src / "배경.pdf", "PDF")
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn)).failed == 0
    yield storage, conn
    conn.close()


def _figs(conn) -> list[tuple[str, int, str]]:
    return conn.execute(
        "SELECT sha256, page_no, text FROM chunks WHERE chunk_type=? ORDER BY sha256", (CHUNK_TYPE,)
    ).fetchall()


def test_background_image_is_not_a_figure(env) -> None:
    storage, conn = env
    pid = conn.execute(
        "SELECT r.pdf_id FROM renditions r JOIN files f ON f.sha256=r.sha256 "
        "WHERE f.rel_path LIKE '%배경.pdf'"
    ).fetchone()[0]
    pdf = pdfium.PdfDocument(storage.blobs.get(pid))
    assert figure_pages(pdf) == []
    pdf.close()


def test_describe_then_resume_and_restore(env) -> None:
    storage, conn = env
    vlm = FakeVlm([DESC, "없음."])
    rep = describe_pages(storage, conn, vlm, limit=1)
    assert (rep.done, rep.described) == (1, 1) and len(_figs(conn)) == 1
    rep2 = describe_pages(storage, conn, vlm)  # 이어서: 남은 이미지 1장만
    assert rep2.done == 1 and rep2.described == 0  # '없음'은 청크 없음
    assert vlm.calls == [1, 1]
    assert describe_pages(storage, conn, vlm).done == 0  # 다 했으면 다시 안 함
    sha, page, text = _figs(conn)[0]
    assert page == 1 and text == DESC
    # 재추출해도 설명 청크가 되살아난다
    conn.execute("DELETE FROM extractions WHERE sha256=?", (sha,))
    extract_job(storage, conn, sha)
    assert [t for _, _, t in _figs(conn)] == [DESC]


def test_search_can_exclude_figure_chunks(env) -> None:
    """그림 설명으로만 찾히는 쪽은 exclude_chunk_types로 빼면 안 나온다 (평가 no-figures 구성)."""
    from satsat.domain.models import Glossary
    from satsat.index import KoreanTokenizer, load_lexical
    from satsat.index.lexical import update_tokens
    from satsat.search import LocalSearchProvider
    from satsat.search.provider import SearchRequest

    storage, conn = env
    describe_pages(storage, conn, FakeVlm([DESC]), limit=1)
    tok = KoreanTokenizer()
    update_tokens(conn, tok)
    provider = LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([]))
    req = SearchRequest("그을린 전선 피복", k=5, vectors=False)
    assert provider.search(req)[0].snippet_source == CHUNK_TYPE
    no_fig = SearchRequest(
        "그을린 전선 피복", k=5, vectors=False, exclude_chunk_types=(CHUNK_TYPE,)
    )
    assert provider.search(no_fig) == []


def test_figure_page_scan_runs_once_per_document(env, monkeypatch) -> None:
    """그림 면적 계산은 문서마다 한 번 (매일 밤·버튼 갱신이 바뀐 게 없으면 몇 초에 끝나게)."""
    import satsat.extract.figures as figs

    storage, conn = env
    calls = []
    real = figs.figure_pages
    monkeypatch.setattr(figs, "figure_pages", lambda pdf: calls.append(1) or real(pdf))
    vlm = FakeVlm([DESC])
    describe_pages(storage, conn, vlm)
    first = len(calls)
    assert first >= 1  # PDF(배경.pdf)는 처음에 계산
    describe_pages(storage, conn, vlm)
    assert len(calls) == first  # 두 번째는 저장된 결과로


def test_invalidate_reprocesses_from_conversion(env) -> None:
    """다시 변환 표시: 결과·쪽 번호에 매인 그림 설명을 지우고 대기로 → 다시 처리하면 돌아온다."""
    from satsat.convert.pipeline import invalidate, page_mismatch_docs

    storage, conn = env
    describe_pages(storage, conn, FakeVlm([DESC]))
    sha = _figs(conn)[0][0]
    assert page_mismatch_docs(conn) == []
    assert invalidate(conn, [sha]) == 1
    assert (
        conn.execute("SELECT status FROM files WHERE sha256=?", (sha,)).fetchone()[0] == "pending"
    )
    assert conn.execute("SELECT COUNT(*) FROM page_figs WHERE sha256=?", (sha,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM renditions WHERE sha256=?", (sha,)).fetchone()[0] == 0
    assert process_pending(conn, make_handler(storage, conn)).done == 1
    assert conn.execute("SELECT COUNT(*) FROM renditions WHERE sha256=?", (sha,)).fetchone()[0] == 1
    assert describe_pages(storage, conn, FakeVlm([DESC])).described == 1  # 다시 설명


def test_group_members_and_external_model(env) -> None:
    storage, conn = env
    a, b = [r[0] for r in conn.execute(
        "SELECT sha256 FROM files WHERE rel_path LIKE '%.png' ORDER BY sha256")]  # fmt: skip
    vlm = FakeVlm([DESC])
    describe_pages(storage, conn, vlm, group_of={a: a, b: a})  # 묶음은 대표만
    assert [s for s, _, _ in _figs(conn)] == [a]
    with pytest.raises(ModelError):
        describe_pages(storage, conn, FakeVlm([DESC], is_external=True))


def test_clean() -> None:
    assert clean(" 없음. ") == "" and clean("```\n없음\n```") == ""
    assert clean(f"  {DESC} ") == DESC
    assert (
        clean("구조도: '발화' $\\rightarrow$ '확대', $50 \\mu m$")
        == "구조도: '발화' → '확대', 50 μm"
    )


def test_renormalize_stored_descriptions(env) -> None:
    """이미 저장된 설명의 수식 표기를 모델 없이 고치고 청크도 다시 만든다."""
    from satsat.extract.figures import renormalize

    storage, conn = env
    describe_pages(storage, conn, FakeVlm([DESC]), limit=1)
    conn.execute("UPDATE page_figs SET text = text || ' $\\rightarrow$ $\\mu$'")
    conn.commit()
    changed = renormalize(conn)
    assert len(changed) == 1
    assert [t for _, _, t in _figs(conn)] == [f"{DESC} → μ"]
    assert renormalize(conn) == []  # 두 번째는 바뀔 것 없음
