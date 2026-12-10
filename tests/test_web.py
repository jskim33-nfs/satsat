"""웹 테스트: 비로그인 접근 차단(PRD 완료 기준 10), 로그인·세션·잠금, CSRF, 검색·열람, 감사 로그."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat.config import Settings
from satsat.domain.models import Glossary, Term
from satsat.index import KoreanTokenizer, load_lexical
from satsat.ingest import process_pending, sync
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider, SearchRequest
from satsat.search.dates import DocDate
from satsat.security import auth
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage
from satsat.web.app import COOKIE, STATIC_DIR, AppContext, create_app

PW = "합성-비밀번호-1234"
ADMIN_PW = "관리자-비밀번호-5678"
H = {"X-Satsat": "1"}


@pytest.fixture
def ctx(tmp_path: Path):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    tok = KoreanTokenizer()
    src = tmp_path / "원본"
    src.mkdir()
    make_text_pdf(
        src / "보안 운영 지침.pdf",
        [
            [(10, "이 지침은 사내 전산 장비 운영 기준을 정한다.")],
            [(10, "ISMS 인증을 위해 접근 제어 정책을 수립하고 점검한다.")],
        ],
    )
    storage = Storage(tmp_path / "data", InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    auth.add_user(conn, "reviewer", PW)
    auth.add_user(conn, "admin", ADMIN_PW, admin=True)
    glossary = Glossary([Term("접근통제", synonyms=("접근 제어",))])
    provider = LocalSearchProvider(conn, load_lexical(conn, tok), glossary)
    yield AppContext(Settings(data_dir=tmp_path / "data"), storage, conn, provider)
    conn.close()


@pytest.fixture
def client(ctx) -> TestClient:
    return TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)


def _login(client: TestClient, user: str = "reviewer", pw: str = PW):
    return client.post("/api/login", json={"username": user, "password": pw}, headers=H)


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x" * 3, path)


# ───────── PRD 완료 기준 10 ─────────


def test_every_route_requires_login(client, ctx) -> None:
    app = client.app
    checked = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or {"GET"}
        if path in ("/login", "/api/login") or path.startswith("/static"):
            continue
        for m in methods - {"HEAD"}:
            r = client.request(m, _concrete(path), headers=H)
            assert r.status_code in (401, 303), (m, path, r.status_code)
            if r.status_code == 303:
                assert r.headers["location"] == "/login"
            checked += 1
    assert checked >= 8
    # 실제 이미지 ID로도, 없는 경로·API 문서로도 못 연다
    image_id = ctx.conn.execute("SELECT image_id FROM pages LIMIT 1").fetchone()[0]
    sha = ctx.conn.execute("SELECT sha256 FROM pages LIMIT 1").fetchone()[0]
    for path in (f"/img/{image_id}", f"/api/page/{sha}/1", "/api/search?q=지침",
                 "/docs", "/openapi.json", "/없는경로"):  # fmt: skip
        assert client.get(path).status_code in (401, 303), path
    # 위조·만료 쿠키도 마찬가지
    client.cookies.set(COOKIE, "forged-token")
    assert client.get("/api/me").status_code == 401


def test_static_has_no_data(client) -> None:
    names = {p.name for p in STATIC_DIR.iterdir()}
    assert names <= {"login.html", "index.html", "view.html", "admin.html", "app.css",
                     "common.js", "login.js", "search.js", "view.js", "admin.js",
                     "logo.svg"}  # fmt: skip
    for p in STATIC_DIR.glob("*.js"):
        assert "innerHTML" not in p.read_text(encoding="utf-8")  # XSS 방지: textContent만


def test_admin_update_button_and_reload(client, ctx) -> None:
    """관리 화면 '지금 갱신': 관리자만, 실행 중이면 409, 끝난 갱신이 생기면 색인을 다시 읽음."""
    from satsat import updates
    from satsat.web.app import reload_if_updated

    launched: list[int] = []
    loaded: list[int] = []
    ctx.update_launcher = lambda c: launched.append(1)
    ctx.index_loader = lambda c: loaded.append(1)
    _login(client)
    assert client.get("/admin").status_code == 403  # 일반 계정
    assert client.post("/api/admin/update", headers=H).status_code == 403
    assert client.get("/api/admin/update").status_code == 403
    client.post("/api/logout", headers=H)
    _login(client, "admin", ADMIN_PW)
    assert client.get("/admin").status_code == 200
    st = client.get("/api/admin/update").json()
    assert st["running"] is None and st["recent"] == [] and st["schedule"] == "02:00"
    assert client.post("/api/admin/update", headers=H).status_code == 202 and launched == [1]

    run_id = updates.start(ctx.conn, "button")  # 실행 중인 갱신이 있으면 새로 시작 안 함
    assert client.post("/api/admin/update", headers=H).status_code == 409 and launched == [1]
    st = client.get("/api/admin/update").json()
    assert st["running"]["id"] == run_id and st["running"]["trigger"] == "button"
    assert not reload_if_updated(ctx)  # 아직 안 끝남
    updates.run_steps(ctx.conn, run_id, [("index", lambda: None)])
    assert reload_if_updated(ctx) and loaded == [1] and ctx.loaded_run == run_id
    assert not reload_if_updated(ctx)  # 같은 갱신으로 두 번 읽지 않음
    actions = [r[0] for r in ctx.conn.execute(
        "SELECT target FROM audit_log WHERE action='admin'")]  # fmt: skip
    assert actions.count("update") == 1


def test_no_download_route(client) -> None:
    paths = [getattr(r, "path", "") for r in client.app.routes]
    assert not any(re.search(r"download|original|pdf|file", p) for p in paths)


# ───────── 로그인·세션 ─────────


def test_login_cookie_flags_and_security_headers(client) -> None:
    r = _login(client)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    me = client.get("/api/me")
    assert me.status_code == 200 and me.json()["username"] == "reviewer"
    assert me.json()["external_models_enabled"] is False
    for h in ("content-security-policy", "x-frame-options", "cache-control"):
        assert h in me.headers
    assert me.headers["cache-control"] == "no-store"


def test_csrf_header_required(client) -> None:
    r = client.post("/api/login", json={"username": "reviewer", "password": PW})
    assert r.status_code == 403
    _login(client)
    assert client.post("/api/logout").status_code == 403
    assert client.post("/api/logout", headers=H).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_wrong_password_then_lockout(client) -> None:
    for _ in range(auth.MAX_FAILURES):
        assert _login(client, pw="틀린-비밀번호-0000").status_code == 401
    r = _login(client)  # 맞는 비밀번호여도 잠김
    assert r.status_code == 429 and "15분" in r.json()["detail"]
    assert _login(client, user="nobody").status_code == 429  # 같은 IP도 잠김


def test_unknown_user_same_message(client) -> None:
    a = _login(client, user="nobody", pw="아무거나-비밀번호-12").json()["detail"]
    b = _login(client, pw="틀린-비밀번호-0000").json()["detail"]
    assert a == b


def test_idle_session_expires(client, ctx) -> None:
    _login(client)
    ctx.conn.execute("UPDATE sessions SET last_seen = ?", (time.time() - auth.IDLE_TIMEOUT - 1,))
    ctx.conn.commit()
    assert client.get("/api/me").status_code == 401
    assert ctx.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


def test_disabled_user_and_password_change_end_sessions(client, ctx) -> None:
    _login(client)
    auth.set_password(ctx.conn, "reviewer", "새-합성-비밀번호-999")
    assert client.get("/api/me").status_code == 401
    _login(client, pw="새-합성-비밀번호-999")
    auth.set_disabled(ctx.conn, "reviewer", True)
    assert client.get("/api/me").status_code == 401
    assert _login(client, pw="새-합성-비밀번호-999").status_code == 401


# ───────── 검색·열람 ─────────


def test_search_page_image_and_audit(client, ctx) -> None:
    _login(client)
    r = client.get("/api/search", params={"q": "접근통제 정책", "mode": "keyword"})
    assert r.status_code == 200
    data = r.json()
    assert data["expanded_terms"] == ["접근통제"]
    top = data["hits"][0]
    assert top["title"] == "보안 운영 지침" and top["page_no"] == 2 and top["thumb"]
    img = client.get(top["thumb"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/webp"
    assert img.content[:4] == b"RIFF"

    page = client.get(f"/api/page/{top['doc_id']}/2").json()
    assert page["prev"] == 1 and page["next"] is None and "접근 제어" in page["text"]
    assert client.get(page["image"]).status_code == 200
    assert client.get(f"/api/page/{top['doc_id']}/9").status_code == 404
    assert client.get("/api/page/zzzz/1").status_code == 404
    # 문서 날짜(D-46): 이 문서엔 날짜가 없다 → 필드는 있고 값은 비움
    assert top["doc_date"] is None and top["date_source"] is None
    assert page["doc_date"] is None and page["date_source"] is None

    actions = [r[0] for r in ctx.conn.execute("SELECT action FROM audit_log ORDER BY id")]
    assert actions[:1] == ["login"] and "search" in actions and "view" in actions
    q = ctx.conn.execute("SELECT target FROM audit_log WHERE action='search'").fetchone()[0]
    assert q == "접근통제 정책"


def test_doc_date_in_search_and_page(client, ctx) -> None:
    """D-46: 검색 결과·쪽 API에 문서 날짜와 출처 (PREP이 '지금 사건 보고인가'를 가릴 때)."""
    _login(client)
    sha = ctx.provider.search(SearchRequest("접근 제어", k=1, vectors=False))[0].doc_id
    ctx.provider._dates = {sha: DocDate(2025, 11, 5, "title")}
    hit = client.get("/api/search", params={"q": "접근통제 정책", "mode": "keyword"}).json()
    assert hit["hits"][0]["doc_date"] == "2025-11-05"
    assert hit["hits"][0]["date_source"] == "title"
    page = client.get(f"/api/page/{sha}/1").json()
    assert page["doc_date"] == "2025-11-05" and page["date_source"] == "title"


def test_history_is_per_user_and_page_strip(client, ctx) -> None:
    _login(client)
    got = [client.get("/api/search", params={"q": q, "mode": "keyword"}).json()
           for q in ("접근통제 정책", "회의 일정", "접근통제 정책")]  # fmt: skip
    # 돌아와서 같은 검색: 보관된 결과 그대로, 새 검색으로 기록하지 않음
    assert [g["cached"] for g in got] == [False, False, True] and got[2]["hits"] == got[0]["hits"]
    n = ctx.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='search'").fetchone()[0]
    assert n == 2
    items = [it["q"] for it in client.get("/api/history").json()["items"]]
    assert items == ["회의 일정", "접근통제 정책"]  # 최근 순, 중복 없음
    sha = ctx.conn.execute("SELECT sha256 FROM pages LIMIT 1").fetchone()[0]
    strip = client.get(f"/api/page/{sha}/1").json()["strip"]
    assert [s["page_no"] for s in strip] == [1, 2] and strip[0]["thumb"].startswith("/img/")
    assert client.get(strip[1]["thumb"]).status_code == 200  # 쪽 띠 썸네일도 열림
    client.post("/api/logout", headers=H)
    _login(client, "admin", ADMIN_PW)
    assert client.get("/api/history").json()["items"] == []  # 남의 검색어는 안 보임
    ctx.examples = ("예시 질문 하나",)
    assert client.get("/api/me").json()["examples"] == ["예시 질문 하나"]


def test_page_side_panel(client, ctx) -> None:
    """원본 화면 오른쪽: 맞는 줄, 그림 설명, 인용한 답변 문장(보관분만), 걸린 쪽, 문서 정보."""
    _login(client)
    top = client.get("/api/search", params={"q": "접근통제 정책", "mode": "keyword"}).json()
    sha = top["hits"][0]["doc_id"]
    with ctx.conn:
        ctx.conn.execute(
            "INSERT INTO page_figs(sha256, page_no, job_version, model, text, created_at) "
            "VALUES (?, 2, 1, 'fake', '구성도: 합성 상자 세 개가 화살표로 이어진다.', 0)",
            (sha,),
        )
    plain = client.get(f"/api/page/{sha}/2").json()
    assert plain["matches"] == [] and plain["cited"] == [] and plain["hit_pages"] == []
    assert plain["figure"].startswith("구성도") and plain["doc"]["fmt"] and plain["doc"]["name"]

    page = client.get(f"/api/page/{sha}/2", params={"q": "접근통제 정책", "hits": "2,1,2"}).json()
    assert page["matches"] and len(page["matches"]) <= 3
    for m in page["matches"]:
        assert m["terms"] and all(t in m["text"].lower() for t in m["terms"])
    assert [h["page_no"] for h in page["hit_pages"]] == [1, 2]  # 중복 없이 쪽 순서
    assert page["cited"] == []  # 답변을 만든 적 없으면 비어 있음 (여기서 새로 만들지 않음)

    # 보관된 답변이 있으면 이 쪽을 인용한 문장만
    ctx.answer_cache[("reviewer", "접근통제 정책", "hybrid")] = (time.monotonic(), {
        "sentences": [{"text": "합성 문장 가", "evidence": [1], "kind": "quote"},
                      {"text": "합성 문장 나", "evidence": [2], "kind": "summary"}],
        "evidence": [{"n": 1, "doc_id": sha, "page_no": 2}, {"n": 2, "doc_id": sha, "page_no": 1}],
    })  # fmt: skip
    cited = client.get(f"/api/page/{sha}/2", params={"q": "접근통제 정책"}).json()["cited"]
    assert cited == [{"text": "합성 문장 가", "kind": "quote", "n": [1]}]
    client.post("/api/logout", headers=H)
    _login(client, "admin", ADMIN_PW)  # 남의 답변은 안 보임
    assert client.get(f"/api/page/{sha}/2", params={"q": "접근통제 정책"}).json()["cited"] == []
    assert client.get(f"/api/page/{sha}/2", params={"hits": "1;2"}).status_code == 422


def test_page_image_watermark(client, ctx) -> None:
    """쪽 이미지는 열람자·시각 워터마크를 찍어 보낸다 (썸네일은 그대로, 저장본은 안 바뀜)."""
    import dataclasses
    import io

    from PIL import Image, ImageChops

    _login(client)
    image_id, thumb_id = ctx.conn.execute("SELECT image_id, thumb_id FROM pages LIMIT 1").fetchone()
    stored = ctx.storage.blobs.get(image_id)
    r = client.get(f"/img/{image_id}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    marked, orig = Image.open(io.BytesIO(r.content)), Image.open(io.BytesIO(stored))
    assert marked.format == "WEBP" and marked.size == orig.size
    assert ImageChops.difference(marked.convert("RGB"), orig.convert("RGB")).getbbox()  # 찍혔다
    assert ctx.storage.blobs.get(image_id) == stored  # 저장본은 그대로
    assert client.get(f"/img/{thumb_id}").content == ctx.storage.blobs.get(thumb_id)
    ctx.settings = dataclasses.replace(ctx.settings, watermark=False)
    assert client.get(f"/img/{image_id}").content == stored


def test_only_page_images_are_served(client, ctx) -> None:
    _login(client)
    pdf_id = ctx.conn.execute("SELECT pdf_id FROM renditions LIMIT 1").fetchone()[0]
    assert ctx.storage.blobs.exists(pdf_id)
    assert client.get(f"/img/{pdf_id}").status_code == 404  # 변환 PDF는 못 연다
    assert client.get("/img/" + "g" * 10).status_code == 404
    assert client.get("/img/../meta.db").status_code == 404


def test_search_validation_and_rate_limit(client, ctx) -> None:
    _login(client)
    assert client.get("/api/search", params={"q": ""}).status_code == 422
    assert client.get("/api/search", params={"q": "가" * 301}).status_code == 422
    ctx.limiter.limits["search"] = 2
    codes = [client.get("/api/search", params={"q": "지침"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_admin_only(client) -> None:
    _login(client)
    assert client.get("/api/admin/status").status_code == 403
    client.post("/api/logout", headers=H)
    _login(client, "admin", ADMIN_PW)
    r = client.get("/api/admin/status")
    assert r.status_code == 200 and r.json()["files"]["done"] == 1


def test_pages_served_after_login(client) -> None:
    assert client.get("/").status_code == 303
    _login(client)
    for path in ("/", "/view"):
        r = client.get(path)
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]


# ───────── 계정 규칙 ─────────


def test_account_rules(ctx) -> None:
    with pytest.raises(ValueError, match="8자"):
        auth.add_user(ctx.conn, "shortpw", "짧은비번")
    with pytest.raises(ValueError, match="계정 이름"):
        auth.add_user(ctx.conn, "X", PW)
    with pytest.raises(ValueError, match="이미"):
        auth.add_user(ctx.conn, "reviewer", PW)
    stored = ctx.conn.execute("SELECT pw_hash FROM users WHERE username='reviewer'").fetchone()[0]
    assert stored.startswith("$argon2id$") and PW not in stored


def test_rate_limiter_window() -> None:
    rl = auth.RateLimiter({"x": 2})
    assert rl.allow("u", "x", now=0) and rl.allow("u", "x", now=1)
    assert not rl.allow("u", "x", now=2)
    assert rl.allow("other", "x", now=2)
    assert rl.allow("u", "x", now=61)


def test_client_ip_trusts_forwarded_only_from_loopback() -> None:
    """Tailscale Funnel이 루프백으로 넘겨준 요청만 X-Forwarded-For(맨 끝 값)를 믿는다."""
    from starlette.requests import Request as StarletteRequest

    from satsat.web.app import _ip

    def req(client: str, fwd: str | None) -> StarletteRequest:
        headers = [(b"x-forwarded-for", fwd.encode())] if fwd else []
        return StarletteRequest({"type": "http", "client": (client, 5000), "headers": headers})

    assert _ip(req("127.0.0.1", "203.0.113.9")) == "203.0.113.9"
    assert _ip(req("127.0.0.1", "10.9.9.9, 203.0.113.9")) == "203.0.113.9"  # 위조 앞값 무시
    assert _ip(req("198.51.100.7", "203.0.113.9")) == "198.51.100.7"  # 바깥 요청의 머리글은 무시
    assert _ip(req("127.0.0.1", None)) == "127.0.0.1"


def test_screen_shells_cacheable_but_data_not(client) -> None:
    """검색·원본 화면 HTML(자료 없는 껍데기)은 no-cache — 브라우저 뒤로 가기가 메모리의 결과
    화면을
    그대로 보이게. 자료(API·이미지)와 로그인 화면은 그대로 no-store."""
    _login(client)
    for path in ("/", "/view"):
        assert client.get(path).headers["cache-control"] == "private, no-cache"
    assert client.get("/api/me").headers["cache-control"] == "no-store"
    assert client.get("/login").headers["cache-control"] == "no-store"
    client.post("/api/logout", headers=H)
    r = client.get("/")
    # 로그아웃 뒤는 로그인 화면으로
    assert r.status_code == 303 and r.headers["cache-control"] == "no-store"


class _FakeSTT:
    def __init__(self) -> None:
        self.got: list[bytes] = []

    def transcribe(self, audio: bytes) -> str:
        self.got.append(audio)
        return "접근 제어 정책"


def test_transcribe_voice(client, ctx) -> None:
    """검색창 마이크: 로그인·CSRF 필요, 꺼져 있으면 503, 너무 크면 413, 음성은 글로만 돌려준다."""
    audio = b"\x1aE\xdf\xa3" + b"0" * 100  # webm 머리 흉내 (가짜 인식기는 내용을 안 본다)
    hdr = {**H, "Content-Type": "audio/webm"}
    assert client.post("/api/transcribe", content=audio, headers=hdr).status_code == 401
    _login(client)
    assert client.get("/api/me").json()["voice"] is False
    assert client.post("/api/transcribe", content=audio, headers=hdr).status_code == 503
    ctx.stt = _FakeSTT()
    assert client.get("/api/me").json()["voice"] is True
    assert client.post("/api/transcribe", content=audio,
                       headers={"Content-Type": "audio/webm"}).status_code == 403  # fmt: skip
    r = client.post("/api/transcribe", content=audio, headers=hdr)
    assert r.status_code == 200 and r.json() == {"text": "접근 제어 정책"}
    assert ctx.stt.got == [audio]
    big = b"0" * 2_000_001
    assert client.post("/api/transcribe", content=big, headers=hdr).status_code == 413
    assert client.post("/api/transcribe", content=b"", headers=hdr).status_code == 400


def test_whisper_needs_model_file(tmp_path) -> None:
    from satsat.models.base import ModelError
    from satsat.models.stt import WhisperSTT

    with pytest.raises(ModelError):
        WhisperSTT(tmp_path)  # model.bin 없음 → 웹 서버는 마이크 없이 뜬다


class _KeepChat:
    model_id = "fake:keep"
    is_external = False

    def __init__(self) -> None:
        self.keep_alive = None
        self.warmed = 0

    def warm(self) -> None:
        self.warmed += 1


def test_admin_standby_setting(client, ctx) -> None:
    """AI 모델 대기 시간: 관리자만, 암호화 DB에 저장, 모델 어댑터에 바로 적용."""
    from satsat.web import standby

    _login(client)  # 일반 계정
    assert client.get("/api/admin/standby").status_code == 403
    assert client.post("/api/admin/standby", json={"value": "1h"}, headers=H).status_code == 403
    client.post("/api/logout", headers=H)
    _login(client, "admin", ADMIN_PW)
    d = client.get("/api/admin/standby").json()
    assert d["value"] == "5m" and [c["value"] for c in d["choices"]][-1] == "-1"
    ctx.chat = _KeepChat()
    assert client.post("/api/admin/standby", json={"value": "1h"}).status_code == 403  # CSRF
    assert client.post("/api/admin/standby", json={"value": "9h"}, headers=H).status_code == 400
    assert client.post("/api/admin/standby", json={"value": "1h"}, headers=H).status_code == 200
    assert ctx.chat.keep_alive == "1h" and standby.get(ctx.conn) == "1h"
    client.post("/api/admin/standby", json={"value": "5m"}, headers=H)
    assert ctx.chat.keep_alive is None  # 기본이면 Ollama 기본에 맡김


def test_keep_warm_reloads_model_only_when_forever_and_unloaded() -> None:
    """대기 시간 '계속'일 때 Ollama 재시작 등으로 모델이 내려가 있으면 다시 올린다."""
    import time

    from satsat.web import standby

    class Chat:
        keep_alive = "-1"
        loaded = False
        warmed = 0

        def is_loaded(self):
            return self.loaded

        def warm(self):
            self.warmed += 1
            self.loaded = True

    class Emb:
        warmed = 0

        def warm_query(self):
            self.warmed += 1

    chat, emb = Chat(), Emb()
    stop = standby.keep_warm_forever(chat=chat, embedder=emb, interval=0.02)
    time.sleep(0.2)
    assert chat.warmed == 1 and emb.warmed == 1  # 올라간 뒤에는 다시 하지 않음
    chat.loaded, chat.keep_alive = False, "1h"  # '계속'이 아니면 건드리지 않음
    time.sleep(0.1)
    stop.set()
    assert chat.warmed == 1


def test_recall_panel_for_product_query(client, ctx) -> None:
    """PRD 완료 기준 9: 제품·브랜드가 든 질의 → 로컬 리콜 DB 레코드를 별도 패널에 (합성 레코드)."""
    from satsat.sources import ExternalRecord, SourceInfo
    from satsat.sources import store as ext_store
    from satsat.web.app import load_external

    class Demo:
        name, label, agency = "demo_recall", "리콜 정보", "합성 기관"
        notice, secret_name = "안내", ""

        def sync(self, since, secret):
            yield ExternalRecord(
                "demo_recall", "r1", "김치냉장고", "2020-12-02",
                (("브랜드", "딤채"), ("제품 결함", "합성 결함 설명")),
                (("딤채", 3.0), ("김치냉장고", 2.0)), "https://example.invalid/r1",
            )  # fmt: skip
            yield ExternalRecord("demo_recall", "r2", "전기히터", "", (), (("전기히터", 2.0),))

    ext_store.sync_source(ctx.conn, Demo(), now=1234.0)
    infos = [SourceInfo("demo_recall", "리콜 정보", "합성 기관", "안내", Demo())]
    ctx.sources, ctx.source_infos = ("demo_recall",), infos
    ctx.external = load_external(ctx.conn, infos)
    ctx.glossary = Glossary([Term("딤채", related=("김치냉장고",))])
    _login(client)
    d = client.get("/api/search", params={"q": "딤채 김치냉장고 화재"}).json()
    [panel] = d["external"]
    assert panel["label"] == "리콜 정보" and panel["total"] == 1 and panel["synced_at"] == 1234.0
    assert panel["items"][0]["title"] == "김치냉장고"
    assert ["제품 결함", "합성 결함 설명"] in panel["items"][0]["fields"]
    assert client.get("/api/search", params={"q": "접근 제어"}).json()["external"] == []
    # 관리 화면: 동기화 상태 (관리자만)
    assert client.get("/api/admin/sources").status_code == 403
    client.post("/api/logout", headers=H)
    _login(client, "admin", ADMIN_PW)
    [s] = client.get("/api/admin/sources").json()["sources"]
    assert s["records"] == 2 and s["status"] == "synced" and s["latest_published"] == "2020-12-02"
