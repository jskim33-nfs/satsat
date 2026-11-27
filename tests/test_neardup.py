"""유사 중복 묶음 테스트: 내용 겹침, 문서 번호가 다르면 안 묶음, 사람이 푼 쌍, 검색 API·채점."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.config import Settings
from satsat.domain.models import Glossary
from satsat.evaluation.metrics import score_question
from satsat.index import KoreanTokenizer, load_lexical
from satsat.index.neardup import (
    doc_code,
    load_groups,
    rebuild_groups,
    signature,
    split_pair,
    update_signatures,
)
from satsat.ingest import process_pending, sync
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider
from satsat.security import auth
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage
from satsat.web.app import AppContext, create_app

CODE = r"DOC-(\d{3})"
H = {"X-Satsat": "1"}
SENT = [
    "현장 도착 후 출입 통제선을 설치하고 사진 촬영 위치를 정한다.",
    "발화 지점 주변의 잔해는 층별로 걷어 내며 위치를 기록한다.",
    "수거한 시료는 밀봉 용기에 담아 번호표를 붙이고 보관한다.",
    "분석 결과는 시료 번호와 함께 표로 정리하여 보고서에 첨부한다.",
    "측정 장비는 사용 전에 교정 상태를 확인하고 점검표에 서명한다.",
    "조사 경위와 판단 근거를 시간 순서대로 서술한다.",
]
FORM = [  # 같은 양식의 시험 절차 (번호만 다른 두 문서가 공유)
    "시험 장치의 전원을 켜고 예열 시간을 기록한다.",
    "시료를 고정대에 올리고 온도 센서를 부착한다.",
    "가열 속도를 일정하게 유지하며 온도 변화를 측정한다.",
    "시험이 끝나면 시료 상태를 촬영하고 결과표에 적는다.",
    "장치를 식힌 뒤 고정대와 센서를 청소한다.",
]
OTHER = [
    "회의 참석자는 다음 분기 예산 계획과 일정 조정을 논의하였다.",
    "교육 과정 운영 방식과 강사 섭외 절차를 정리하였다.",
    "사무실 이전에 따른 비품 목록과 배치도를 작성하였다.",
]


def _pages(sents: list[str], extra: str = "") -> list[list[tuple[float, str]]]:
    pages = [[(11, s), (11, s + " 이 절차는 모든 조사에 적용한다.")] for s in sents]
    if extra:
        pages.append([(11, extra)])
    return pages


@pytest.fixture
def ctx(tmp_path: Path):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(src / "화재 조사 절차 초안.pdf", _pages(SENT))
    make_text_pdf(src / "화재조사 절차(개정).pdf", _pages(SENT, "개정 이력: 서식 일부 변경."))
    make_text_pdf(src / "DOC-101 시험 절차.pdf", _pages(FORM))
    make_text_pdf(src / "DOC-102 시험 절차.pdf", _pages(FORM))  # 같은 양식, 번호만 다름
    make_text_pdf(src / "회의록.pdf", _pages(OTHER))
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    tok = KoreanTokenizer()
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    auth.add_user(conn, "reviewer", "합성-비밀번호-1234")
    provider = LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([]))
    yield AppContext(Settings(data_dir=tmp_path / "data"), storage, conn, provider)
    conn.close()


def _names(conn) -> dict[str, str]:
    return {sha: rel for rel, sha in conn.execute("SELECT rel_path, sha256 FROM files")}


def test_signature_and_code() -> None:
    assert signature(["짧은", "문서"]) is None
    words = [f"낱말{i}" for i in range(60)]
    assert (signature(words) == signature(list(words))).all()
    assert doc_code("DOC-101 시험 절차.pdf", __import__("re").compile(CODE)) == "101"
    assert doc_code("회의록.pdf", None) is None


def test_groups_follow_content_and_doc_codes(ctx) -> None:
    conn = ctx.conn
    assert update_signatures(conn) == 5
    assert update_signatures(conn) == 0  # 토큰이 그대로면 다시 계산하지 않음
    rep = rebuild_groups(conn, CODE)
    names = _names(conn)
    groups: dict[str, set[str]] = {}
    for sha, gid in load_groups(conn).items():
        groups.setdefault(gid, set()).add(names[sha])
    assert list(groups.values()) == [{"화재 조사 절차 초안.pdf", "화재조사 절차(개정).pdf"}]
    assert rep.groups == 1 and rep.grouped_docs == 2
    # 번호가 없으면(팩에 doc_code 없음) 같은 양식의 두 문서도 묶인다 → 번호 규칙이 막아 준 것
    rebuild_groups(conn, None)
    assert len({g for g in load_groups(conn).values()}) == 2

    # 사람이 "같은 문서 아님"으로 풀면 묶지 않는다
    by_name = {v: k for k, v in names.items()}
    split_pair(conn, by_name["화재조사 절차(개정).pdf"], by_name["화재 조사 절차 초안.pdf"])
    rebuild_groups(conn, CODE)
    assert load_groups(conn) == {}


def test_same_name_other_format_is_grouped(tmp_path: Path) -> None:
    """이름이 같은 다른 형식: 쪽 수가 같으면 글 순서가 달라도(또는 글이 없어도) 묶는다."""
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    from PIL import Image

    src = tmp_path / "원본"
    (src / "a").mkdir(parents=True)
    (src / "b").mkdir()
    make_text_pdf(src / "a" / "합성 현장 점검 기록.pdf", [[(11, SENT[0]), (11, SENT[1])]])
    Image.new("RGB", (300, 400), "white").save(
        src / "b" / "합성 현장 점검 기록.png"
    )  # 1쪽, 글 없음
    make_text_pdf(src / "a" / "짧은이름.pdf", [[(11, SENT[2])]])
    Image.new("RGB", (300, 400), "gray").save(src / "b" / "짧은이름.png")  # 이름이 짧아 규칙 밖
    make_text_pdf(src / "a" / "합성 회의 기록 모음.pdf", _pages(OTHER))  # 3쪽
    make_text_pdf(src / "b" / "합성 회의 기록 모음.pdf", _pages(FORM))  # 5쪽, 다른 내용
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert (
        process_pending(conn, make_handler(storage, conn, tokenizer=KoreanTokenizer())).failed == 0
    )
    update_signatures(conn)
    rebuild_groups(conn, CODE)
    names = _names(conn)
    groups: dict[str, set[str]] = {}
    for sha, gid in load_groups(conn).items():
        groups.setdefault(gid, set()).add(names[sha])
    assert list(groups.values()) == [{"a/합성 현장 점검 기록.pdf", "b/합성 현장 점검 기록.png"}]
    conn.close()


def test_ai_figure_chunks_do_not_split_groups(ctx) -> None:
    """대표 문서에만 붙는 AI 그림 설명이 서명을 바꿔 묶음을 깨면 안 된다."""
    conn = ctx.conn
    update_signatures(conn)
    rebuild_groups(conn, CODE)
    before = load_groups(conn)
    rep_sha = next(iter(set(before.values())))
    desc = " ".join(f"그림낱말{i}" for i in range(200))  # 서명을 크게 흔들 만큼 긴 설명
    with conn:
        cid = conn.execute(
            "INSERT INTO chunks(sha256, page_no, seq, heading_path, text, chunk_type) "
            "VALUES (?, 1, 9999, '', ?, 'figure')",
            (rep_sha, desc),
        ).lastrowid
        conn.execute(
            "INSERT INTO chunk_tokens(chunk_id, tokenizer, tokens) VALUES (?, 'kiwi', ?)",
            (cid, desc),
        )
    assert update_signatures(conn) == 0  # 생성 청크는 서명에 안 들어감
    rebuild_groups(conn, CODE)
    assert load_groups(conn) == before


def test_admin_groups_split_and_undo(ctx) -> None:
    """관리 화면: 묶음 목록, 문서 하나 빼기, 되돌리기 (관리자만). 점검 목록도 관리자만."""
    update_signatures(ctx.conn)
    rebuild_groups(ctx.conn, CODE)
    ctx.group_of = load_groups(ctx.conn)
    ctx.doc_code = CODE
    auth.add_user(ctx.conn, "boss", "합성-관리자-비밀번호-5678", admin=True)
    client = TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)
    client.post("/api/login", json={"username": "reviewer", "password": "합성-비밀번호-1234"},
                headers=H)  # fmt: skip
    assert client.get("/api/admin/groups").status_code == 403
    assert client.get("/api/admin/problems").status_code == 403
    client.post("/api/logout", headers=H)
    client.post("/api/login", json={"username": "boss", "password": "합성-관리자-비밀번호-5678"},
                headers=H)  # fmt: skip
    d = client.get("/api/admin/groups").json()
    assert len(d["groups"]) == 1 and len(d["groups"][0]) == 2 and d["split_docs"] == []
    one = d["groups"][0][0]["doc_id"]
    assert all(m["fmt"] == "PDF" and m["pages"] for m in d["groups"][0])

    r = client.post("/api/admin/groups/split", json={"doc_id": one}, headers=H).json()
    assert r["pairs"] == 1 and r["groups"] == 0 and ctx.group_of == {}
    d = client.get("/api/admin/groups").json()
    assert d["groups"] == [] and len(d["split_docs"]) == 2  # 뺀 쌍의 두 문서
    assert one in {s["doc_id"] for s in d["split_docs"]}
    r = client.post("/api/admin/groups/unsplit", json={"doc_id": one}, headers=H).json()
    assert r["groups"] == 1 and len(ctx.group_of) == 2
    bad = client.post("/api/admin/groups/split", json={"doc_id": "0" * 64}, headers=H)
    assert bad.status_code == 404
    assert (
        client.post("/api/admin/groups/split", json={"doc_id": "x"}, headers=H).status_code == 422
    )
    p = client.get("/api/admin/problems").json()
    assert p["failures_total"] == 0 and p["ocr_low"] == [] and isinstance(p["quality"], list)
    assert client.get("/api/admin/sources").json() == {"sources": []}
    targets = [r[0] for r in ctx.conn.execute("SELECT target FROM audit_log WHERE action='admin'")]
    assert f"split:{one}" in targets and f"unsplit:{one}" in targets


def test_search_api_folds_group_and_metrics_use_groups(ctx) -> None:
    update_signatures(ctx.conn)
    rebuild_groups(ctx.conn, CODE)
    ctx.group_of = load_groups(ctx.conn)
    client = TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)
    client.post("/api/login", json={"username": "reviewer", "password": "합성-비밀번호-1234"},
                headers=H)  # fmt: skip
    data = client.get("/api/search", params={"q": "시료 밀봉 용기 번호표", "k": 40}).json()
    grouped = {h["doc_id"]: h["group"] for h in data["hits"]}
    gid = next(iter(set(ctx.group_of.values())))
    members = data["groups"][gid]
    assert {m["doc_id"] for m in members} == {s for s, g in ctx.group_of.items() if g == gid}
    assert all(m["fmt"] == "PDF" and m["title"] for m in members)
    assert sum(1 for g in grouped.values() if g == gid) == 2  # 두 판 모두 같은 묶음 ID

    # 채점: 정답이 한 판이어도 다른 판이 상위에 오면 맞힌 것 (화면에서 한 카드)
    a, b = sorted(s for s, g in ctx.group_of.items() if g == gid)
    pages = [(b, 1), ("다른문서", 1)]
    assert score_question("q", "t", pages, {a}, set()).doc_hit5 == 0.0
    assert score_question("q", "t", pages, {a}, set(), ctx.group_of).doc_hit5 == 1.0
