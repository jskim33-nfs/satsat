"""답변 테스트: 근거 묶음, 근거 검증(번호·인용), "확인되지 않음", 외부 모델 차단, 답변 API."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.answer import NOT_FOUND, Evidence, answer, build_evidence, build_messages, verify
from satsat.answer.core import SYSTEM_PROMPT
from satsat.config import Settings
from satsat.domain.models import Glossary
from satsat.index import KoreanTokenizer, load_lexical
from satsat.ingest import process_pending, sync
from satsat.models.base import ModelError, ModelResult
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider
from satsat.search.provider import SearchRequest
from satsat.security import auth
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage
from satsat.web.app import AppContext, create_app

H = {"X-Satsat": "1"}
PW = "합성-비밀번호-1234"
EV = [
    Evidence(
        1, "a" * 64, 2, "보안 운영 지침", "ISMS 인증을 위해 접근 제어 정책을 수립하고 점검한다."
    ),
    Evidence(2, "b" * 64, 1, "회의록", "다음 회의 일정과 참석자를 정리하였다."),
]


@dataclass
class FakeChat:
    reply: str | Exception
    model_id: str = "fake:model"
    is_external: bool = False
    calls: list = field(default_factory=list)

    def generate(self, messages, *, images=None, schema=None) -> ModelResult:
        self.calls.append((messages, schema))
        if isinstance(self.reply, Exception):
            raise self.reply
        return ModelResult(self.reply, self.model_id, {"eval_count": 5})


@dataclass
class StreamChat(FakeChat):
    """generate_stream이 있는 모델: 답 글을 7글자씩 흘린다."""

    def generate_stream(self, messages, *, schema=None):
        self.calls.append((messages, schema))
        if isinstance(self.reply, Exception):
            raise self.reply
        for i in range(0, len(self.reply), 7):
            yield self.reply[i : i + 7]


def _reply(answerable: bool, *sentences: tuple[str, list, str]) -> str:
    return json.dumps(
        {"answerable": answerable,
         "sentences": [{"text": t, "evidence": e, "kind": k} for t, e, k in sentences]},
        ensure_ascii=False,
    )  # fmt: skip


# ───────── 근거 검증 ─────────


def test_sentences_without_valid_evidence_are_dropped() -> None:
    raw = _reply(
        True,
        ("접근 제어 정책을 수립하고 점검한다. [1]", [1], "summary"),
        ("근거 없는 일반 지식 문장", [], "summary"),
        ("없는 번호를 댄 문장", [7], "summary"),
        ("문자열 번호", ["1"], "summary"),
    )
    found, sents, dropped, err = verify(raw, EV)
    assert found and not err and dropped == 3
    assert [(s.text, s.evidence) for s in sents] == [("접근 제어 정책을 수립하고 점검한다.", (1,))]


def test_quote_must_appear_in_cited_evidence() -> None:
    raw = _reply(
        True,
        ("“ISMS 인증을 위해 접근 제어 정책을 수립하고 점검한다.”", [1], "quote"),
        ("접근 제어 정책은 매일 바꾼다.", [1], "quote"),  # 근거에 없는 '인용'
        ("다음 회의 일정과 참석자를 정리하였다.", [1], "quote"),  # 다른 근거의 글
    )
    _, sents, _, _ = verify(raw, EV)
    assert [(s.kind, s.downgraded) for s in sents] == [
        ("quote", False), ("summary", True), ("summary", True),
    ]  # fmt: skip


def test_near_quote_is_fixed_to_source_text() -> None:
    """모델이 옮기며 띄어쓰기·한두 글자를 바꾼 인용은 근거 원문 그대로로 바로잡는다."""
    raw = _reply(
        True,
        ("ISMS 인증을 위하여 접근제어 정책을 수립하고 점검한다", [1], "quote"),  # 거의 같음
        ("접근 제어 정책을 수립하고", [1], "quote"),  # 문장 일부 (글자 그대로)
        ("접근 제어 정책은 매일 바꾼다.", [1], "quote"),  # 다른 내용 → 요약으로
    )
    _, sents, _, _ = verify(raw, EV)
    assert [(s.kind, s.fixed, s.downgraded) for s in sents] == [
        ("quote", True, False), ("quote", False, False), ("summary", False, True),
    ]  # fmt: skip
    assert sents[0].text == "ISMS 인증을 위해 접근 제어 정책을 수립하고 점검한다"
    assert sents[0].text in EV[0].text  # 화면의 '원문 인용'은 근거에 글자 그대로 있다


def test_match_quote_partial_span_and_threshold() -> None:
    from satsat.answer.core import match_quote

    text = "시료는 밀봉 용기에 담아 번호표를 붙인다. 분석 전까지 직사광선을 피해 보관한다."
    assert match_quote("분석전까지 직사 광선을 피해 보관한다", [text]) == (
        "분석 전까지 직사광선을 피해 보관한다"
    )
    assert match_quote("밀봉 용기에 담아", [text]) == "밀봉 용기에 담아"  # 문장 안의 일부만
    assert match_quote("전혀 관계없는 문장입니다", [text]) is None
    assert match_quote("짧", [text]) is None


def test_not_found_cases() -> None:
    assert verify(_reply(False), EV)[0] is False
    # 답할 수 있다고 했어도 검증 후 남은 문장이 없으면 확인되지 않음
    assert verify(_reply(True, ("근거 없음", [], "summary")), EV)[:2] == (False, [])
    # 답할 수 없다고 하면서 문장을 쓴 경우: 문장을 내보내지 않는다
    assert verify(_reply(False, ("지어낸 문장", [1], "summary")), EV)[:2] == (False, [])
    assert verify("이건 JSON이 아님", EV)[3] == "bad_json"
    assert verify(_reply(True, (NOT_FOUND, [1], "summary")), EV)[0] is False


def test_answer_without_evidence_does_not_call_model() -> None:
    chat = FakeChat(_reply(True, ("무엇이든", [1], "summary")))
    res = answer(None, "질문", [], chat)  # type: ignore[arg-type]
    assert not res.found and chat.calls == []


def test_model_error_and_external_model() -> None:
    from satsat.answer import answer_from_evidence

    res = answer_from_evidence("질문", list(EV), FakeChat(ModelError("x")))
    assert not res.found and res.error == "ModelError"
    with pytest.raises(ModelError):
        answer_from_evidence("질문", list(EV), FakeChat("{}", is_external=True))


def test_complete_items_only_closed_objects() -> None:
    from satsat.answer.core import complete_items

    full = _reply(True, ('중괄호 } 와 따옴표 " 가 든 문장', [1], "summary"), ("둘째", [2], "quote"))
    cut = full[: full.index("둘째")]  # 둘째 문장을 쓰는 중
    ok, items = complete_items(cut)
    assert ok is True and len(items) == 1 and items[0]["text"].startswith("중괄호 }")
    assert complete_items(full)[1][1]["text"] == "둘째"
    assert complete_items('{"answerable": fa') == (None, [])


def test_answer_stream_yields_checked_sentences_then_same_final() -> None:
    from satsat.answer import AnswerResult, Sentence, answer_from_evidence, answer_stream

    reply = _reply(True, ("접근 제어 정책을 수립하고", [1], "quote"),
                   ("지어낸 문장", [9], "summary"),
                   ("근거에 없는 인용입니다", [2], "quote"))  # fmt: skip
    events = list(answer_stream("질문", list(EV), StreamChat(reply)))
    live = [e for e in events if isinstance(e, Sentence)]
    final = events[-1]
    assert isinstance(final, AnswerResult) and final.found
    # 흘려 보낸 문장 = 최종 검증 문장 (근거 번호 없는 문장은 버리고, 근거에 없는 인용은 요약으로)
    assert live == final.sentences
    assert [s.kind for s in live] == ["quote", "summary"]
    assert final.sentences == answer_from_evidence("질문", list(EV), FakeChat(reply)).sentences
    # '답 없음'이면 문장을 흘리지 않는다
    no = list(answer_stream("질문", list(EV), StreamChat(_reply(False, ("무엇", [1], "summary")))))
    assert len(no) == 1 and not no[0].found
    err = list(answer_stream("질문", list(EV), StreamChat(ModelError("x"))))
    assert err[-1].error == "ModelError"


def test_prompt_shape() -> None:
    msgs = build_messages("접근통제 정책은?", EV, pack_prompt="분야 보강 문장")
    assert msgs[0]["role"] == "system" and msgs[0]["content"].startswith(SYSTEM_PROMPT)
    assert "분야 보강 문장" in msgs[0]["content"]
    user = msgs[1]["content"]
    assert "[1] 보안 운영 지침 (2쪽)" in user and "[2] 회의록 (1쪽)" in user
    assert user.index("[질문]") < user.index("[근거]")


# ───────── 색인된 자료로 ─────────


@pytest.fixture
def ctx(tmp_path: Path):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    tok = KoreanTokenizer()
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(
        src / "보안 운영 지침.pdf",
        [  # 쪽마다 다른 문장 (같은 줄이 반복되면 머리말로 지워진다)
            [(10, f"접근 제어 정책을 수립하고 {w} 점검한다.")]
            for w in ("매일", "매주", "분기마다", "해마다", "수시로")
        ],
    )
    make_text_pdf(src / "회의록.pdf", [[(10, "다음 회의에서 접근 제어 정책을 논의한다.")]])
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    auth.add_user(conn, "reviewer", PW)
    provider = LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([]))
    yield AppContext(Settings(data_dir=tmp_path / "data"), storage, conn, provider)
    conn.close()


def test_build_evidence_caps_pages_per_document(ctx) -> None:
    hits = ctx.provider.search(SearchRequest("접근 제어 정책", k=10))
    ev = build_evidence(ctx.conn, hits, per_doc=3)
    per = {}
    for e in ev:
        per[e.doc_id] = per.get(e.doc_id, 0) + 1
    assert max(per.values()) == 3 and len(per) == 2  # 5쪽 문서가 근거를 독차지하지 않음
    assert [e.n for e in ev] == list(range(1, len(ev) + 1))
    assert all("접근 제어 정책" in e.text for e in ev)


def test_answer_api(ctx) -> None:
    client = TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)
    body = {"q": "접근 제어 정책"}
    assert client.post("/api/answer", json=body, headers=H).status_code == 401  # 로그인 필요
    client.post("/api/login", json={"username": "reviewer", "password": PW}, headers=H)
    assert client.post("/api/answer", json=body, headers=H).status_code == 503  # 모델 꺼짐

    ctx.chat = FakeChat(_reply(True, ("접근 제어 정책을 수립하고", [1], "quote"),
                               ("지어낸 문장", [9], "summary")))  # fmt: skip
    r = client.post("/api/answer", json=body, headers=H)
    assert r.status_code == 200
    data = r.json()
    assert data["found"] and len(data["sentences"]) == 1
    assert data["sentences"][0]["kind"] == "quote"
    assert [e["n"] for e in data["evidence"]] == [1]  # 인용한 근거만
    assert data["evidence"][0]["thumb"].startswith("/img/")
    assert len(data["evidence"][0]["doc_id"]) == 64
    assert "doc_date" in data["evidence"][0] and "date_source" in data["evidence"][0]  # D-46
    actions = [r[0] for r in ctx.conn.execute("SELECT action FROM audit_log")]
    assert "answer" in actions and data["cached"] is False

    assert data["lead"] == 1  # 크게 보여 줄 근거 = 가장 많이 인용된 근거
    # 원본을 보고 돌아와 같은 질문을 다시 부르면 모델을 다시 돌리지 않는다 (감사 로그도 처음 한 번)
    again = client.post("/api/answer", json=body, headers=H).json()
    assert again["cached"] is True and again["sentences"] == data["sentences"]
    assert len(ctx.chat.calls) == 1
    n_audit = ctx.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='answer'").fetchone()[0]
    assert n_audit == 1

    ctx.chat = FakeChat(_reply(False))
    body = {"q": "접근 제어 정책 점검"}  # 다른 질문은 새로 만든다
    data = client.post("/api/answer", json=body, headers=H).json()
    assert data["found"] is False and data["not_found_text"] == NOT_FOUND
    assert data["sentences"] == [] and data["evidence"] == []
    assert client.post("/api/answer", json=body).status_code == 403  # CSRF 헤더 필수


def test_answer_stream_api(ctx) -> None:
    client = TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)
    body = {"q": "접근 제어 정책"}
    assert client.post("/api/answer/stream", json=body, headers=H).status_code == 401
    client.post("/api/login", json={"username": "reviewer", "password": PW}, headers=H)
    assert client.post("/api/answer/stream", json=body).status_code == 403  # CSRF 헤더 필수
    ctx.chat = StreamChat(_reply(True, ("접근 제어 정책을 수립하고", [1], "quote"),
                                 ("지어낸 문장", [9], "summary")))  # fmt: skip
    r = client.post("/api/answer/stream", json=body, headers=H)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert [x["type"] for x in lines] == ["sentence", "done"]
    assert lines[0]["cites"][0]["n"] == 1 and len(lines[0]["cites"][0]["doc_id"]) == 64
    done = lines[-1]
    assert done["found"] and done["sentences"][0]["text"] == lines[0]["text"]
    assert done["evidence"][0]["thumb"].startswith("/img/") and done["lead"] == 1
    # 보관된 답: 모델을 다시 부르지 않고 최종 답 한 줄
    again = [
        json.loads(x)
        for x in client.post("/api/answer/stream", json=body, headers=H).text.splitlines()
    ]
    assert len(again) == 1 and again[0]["type"] == "done" and again[0]["cached"] is True
    assert len(ctx.chat.calls) == 1
    # 일반 답변 경로도 같은 보관분을 쓴다
    assert client.post("/api/answer", json=body, headers=H).json()["cached"] is True
