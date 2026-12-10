"""웹 서비스 (FastAPI). 실행: `python -m satsat.cli serve` (또는 uvicorn satsat.web.app:app).

보안 (SECURITY.md 3절):
- 기본 거부: 로그인 화면·로그인 API·정적 파일 외 모든 경로는 세션 필요
  (미들웨어 — 새 경로도 자동 보호).
- 세션 쿠키 HttpOnly·Secure·SameSite=Strict. 상태를 바꾸는 요청은 X-Satsat 헤더 필수(CSRF).
- 원본 파일 다운로드 경로 없음. 이미지는 등록된 페이지 이미지·썸네일만, 메모리에서 복호화해 보낸다.
- API 문서(/docs, /openapi.json) 비활성. 응답은 캐시 금지, CSP는 같은 출처만.
- 감사 로그(로그인·검색·열람)는 암호화 DB에. 애플리케이션 로그에 원문을 남기지 않는다.
"""

from __future__ import annotations

import json
import queue
import re
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlcipher3
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from satsat import updates
from satsat.answer import NOT_FOUND, Sentence, answer_from_evidence, answer_stream, build_evidence
from satsat.config import Settings
from satsat.convert.pipeline import list_failures
from satsat.extract.figures import ensure_schema as fig_schema
from satsat.extract.figures import fig_summary
from satsat.extract.ocrjob import ensure_schema as ocr_schema
from satsat.extract.ocrjob import low_agreement_pages, ocr_summary, page_ocr_info
from satsat.index.neardup import list_splits, load_groups, rebuild_groups, split_out, unsplit
from satsat.models.base import ChatModel, ModelError
from satsat.search.photo import PhotoError, normalize_photo, photo_query
from satsat.search.provider import LocalSearchProvider, SearchRequest
from satsat.security import auth
from satsat.security.watermark import stamp
from satsat.sources import SourceInfo
from satsat.sources import store as ext_store
from satsat.sources.match import ExternalMatcher
from satsat.store.blobs import is_valid_blob_id
from satsat.store.storage import Storage
from satsat.web import standby

STATIC_DIR = Path(__file__).resolve().parent / "static"
COOKIE = "satsat_session"
CSRF_HEADER = "x-satsat"
PUBLIC_PATHS = {"/login", "/api/login"}
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self'; script-src 'self'; style-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Strict-Transport-Security": "max-age=31536000",
}
HISTORY_MAX = 8
PAGE_STRIP = 4  # 원본 화면 쪽 띠: 앞뒤로 이만큼
MATCH_LINES = 3  # 원본 화면 "검색어와 맞는 부분" 줄 수
MATCH_LINE_CHARS = 300
HIT_PAGES_MAX = 20  # 원본 화면 "이 문서에서 검색에 걸린 다른 쪽" 최대 개수
RATE_LIMITS = {"search": 60, "image": 300, "page": 120, "answer": 20, "voice": 30, "photo": 20}
# 서비스 토큰(D-45, PREP 등): 회의 자료 하나에 여러 번 묻는다 → 사람보다 넉넉히, 토큰마다 따로 셈
RATE_LIMITS |= {f"svc_{k}": v * 5 for k, v in RATE_LIMITS.items()}
MAX_AUDIO_BYTES = 2_000_000  # 마이크 녹음 한 번 (압축된 30초 남짓이면 수백 KB)
MAX_PHOTO_BYTES = 15_000_000  # 사진 한 장 (화면이 줄여 보내지만, 못 줄이면 휴대폰 원본 그대로)
ANSWER_EVIDENCE_HITS = 20  # 답변 근거를 고를 검색 결과 쪽 수
LOW_RELEVANCE = 0.05  # 재정렬 점수가 이보다 낮은 결과는 화면에서 접는다 (bge 기준, D-35)
# 같은 사용자·같은 질문은 이 시간 안에 다시 찾거나 만들지 않는다 (원본 보고 돌아올 때)
CACHE_SECONDS = 600
CACHE_MAX = 64  # 메모리에만 둔다 (디스크에 쓰지 않음)
RELOAD_CHECK_SECONDS = 60  # 갱신이 끝났는지 확인하는 주기 (끝나면 색인을 다시 읽음)
ADMIN_RECENT_RUNS = 10
ADMIN_LIST_MAX = 200  # 관리 화면 점검 목록 최대 개수


@dataclass
class AppContext:
    settings: Settings
    storage: Storage
    conn: sqlcipher3.Connection
    provider: LocalSearchProvider
    chat: ChatModel | None = None  # 답변 모델 (None이면 답변 끔)
    answer_prompt: str = ""  # 도메인 팩 prompts/answer.md
    photo_prompt: str = ""  # 도메인 팩 prompts/photo.md (사진 → 검색어 분야 안내)
    examples: tuple[str, ...] = ()  # 도메인 팩 예시 질문 (첫 화면)
    stt: Any = None  # 음성 인식 (None이면 마이크 버튼 없음, D-39)
    pack_title: str = ""
    group_of: dict[str, str] = field(default_factory=dict)  # 유사 중복 묶음: sha256 → 묶음 ID
    lock: threading.RLock = field(default_factory=threading.RLock)
    gpu_lock: threading.Lock = field(default_factory=threading.Lock)  # 답변 생성은 한 번에 하나
    # 원본 보고 돌아올 때 다시 만들지 않게: 키 → (시각, 응답). 메모리에만
    answer_cache: OrderedDict = field(default_factory=OrderedDict)  # (사용자, 질문, 방식)
    search_cache: OrderedDict = field(default_factory=OrderedDict)  # (사용자, 질문, 방식, k)
    limiter: auth.RateLimiter = field(default_factory=lambda: auth.RateLimiter(RATE_LIMITS))
    doc_code: str | None = None  # 팩의 문서 번호 규칙 (묶음 다시 계산할 때)
    sources: tuple[str, ...] = ()  # 팩의 외부 자료 연계 (관리 화면 표시)
    source_infos: list[SourceInfo] = field(default_factory=list)  # 커넥터 설명 (패널 이름·기관)
    external: dict[str, ExternalMatcher] = field(default_factory=dict)  # 이름 → 로컬 레코드 맞춤
    glossary: Any = None  # 팩 용어 사전 (외부 자료 맞춤에 질의의 사전 표기를 씀)
    loaded_run: int = 0  # 지금 올린 색인이 반영한 마지막 갱신 id (updates.last_finished_id)
    # 관리 화면 '지금 갱신': 별도 프로세스로 `cli update --trigger button` (테스트에서는 바꿔 끼움)
    update_launcher: Callable[[AppContext], None] | None = None
    index_loader: Callable[[AppContext], None] | None = (
        None  # 색인 다시 읽기 (build_context가 채움)
    )


class AnswerBody(BaseModel):
    q: str = Field(min_length=1, max_length=300)
    mode: str = Field("hybrid", pattern="^(hybrid|keyword)$")


class StandbyBody(BaseModel):
    value: str = Field(max_length=8)  # AI 모델 대기 시간 (standby.CHOICES)


class DocBody(BaseModel):
    doc_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def _ip(request: Request) -> str:
    """접속자 IP (로그인 실패 제한·속도 제한·감사 로그). 외부 공개는 이 PC의 Tailscale Funnel이
    루프백으로 넘겨준다 → 루프백에서 온 요청일 때만 X-Forwarded-For를 믿고, 그 맨 끝 값
    (프록시가 붙인 값)을 쓴다. 바깥에서 온 요청의 같은 머리글은 무시한다 (위조 방지)."""
    host = request.client.host if request.client else "unknown"
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd and host in ("127.0.0.1", "::1"):
        last = fwd.split(",")[-1].strip()
        if last:
            return last
    return host


def _cache_get(cache: OrderedDict, key: tuple) -> dict | None:
    """보관된 응답 (만료 전이면). 호출하는 쪽이 ctx.lock을 잡고 부른다."""
    hit = cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        cache.move_to_end(key)
        return hit[1]
    return None


def _cache_put(cache: OrderedDict, key: tuple, payload: dict) -> None:
    cache[key] = (time.monotonic(), payload)
    while len(cache) > CACHE_MAX:
        cache.popitem(last=False)


def _lead_evidence(cites: list[list[int]]) -> int | None:
    """가장 많은 문장이 인용한 근거 번호 (같으면 작은 번호). 인용이 없으면 None."""
    counts: dict[int, int] = {}
    for ns in cites:
        for n in ns:
            counts[n] = counts.get(n, 0) + 1
    return min(counts, key=lambda n: (-counts[n], n)) if counts else None


def _group_members(ctx: AppContext, docs: set[str]) -> dict[str, list[dict]]:
    """결과에 나온 문서의 유사 중복 묶음 → 묶음의 모든 판 (제목·형식). 2개 이상인 묶음만."""
    gids = {ctx.group_of[d] for d in docs if d in ctx.group_of}
    if not gids:
        return {}
    out: dict[str, list[dict]] = {g: [] for g in gids}
    members = [sha for sha, g in ctx.group_of.items() if g in gids]
    with ctx.lock:
        names = dict(
            ctx.conn.execute(
                "SELECT sha256, MIN(rel_path) FROM files WHERE status='done' AND sha256 IN "
                f"({','.join('?' * len(members))}) GROUP BY sha256",
                members,
            )
        )
    for sha in sorted(members):
        ext = Path(names.get(sha, "")).suffix.lstrip(".").upper()
        out[ctx.group_of[sha]].append(
            {"doc_id": sha, "title": ctx.provider.titles.get(sha, ""), "fmt": ext}
        )
    return out


def _matched_lines(text: str, weights: dict[str, float], top: int = MATCH_LINES) -> list[dict]:
    """쪽 글에서 검색어(확장 포함)가 가장 많이 든 줄 → [{text, terms}] (쪽 안 순서대로).

    terms는 화면에서 강조할 낱말. 원래 질의 낱말이 확장 낱말보다 무겁다(weights)."""
    terms = sorted((t for t in weights if len(t) >= 2), key=len, reverse=True)
    scored = []
    for i, line in enumerate(ln.strip() for ln in text.splitlines()):
        if not line:
            continue
        low = line.lower()
        found = [t for t in terms if t in low]
        if found:
            scored.append((sum(weights[t] for t in found), i, line[:MATCH_LINE_CHARS], found))
    best = sorted(scored, key=lambda x: (-x[0], x[1]))[:top]
    return [{"text": ln, "terms": found} for _, _, ln, found in sorted(best, key=lambda x: x[1])]


def load_external(conn: sqlcipher3.Connection, infos: list[SourceInfo]) -> dict:
    """외부 자료 레코드(암호화 DB)를 메모리에 올린다. 검색할 때 밖으로 나가지 않는다 (D-06)."""
    return {i.name: ExternalMatcher(ext_store.load_records(conn, i.name)) for i in infos}


def _external_panels(ctx: AppContext, q: str, expanded: Any) -> list[dict]:
    """질의에 맞는 외부 자료 (예: 리콜) — 내부 문서 결과와 섞지 않고 별도 패널로."""
    if not ctx.external:
        return []
    terms: list[str] = []
    related: list[str] = []
    for m in expanded.matches:
        t = ctx.glossary.find(m.canonical) if ctx.glossary is not None else None
        if t is not None:
            terms += t.surfaces()
            related += t.related
    panels = []
    for info in ctx.source_infos:
        matcher = ctx.external.get(info.name)
        if matcher is None or not len(matcher):
            continue
        items, total = matcher.match(q, terms, related)
        if not items:
            continue
        with ctx.lock:
            st = ext_store.status(ctx.conn, info.name)
        panels.append({
            "name": info.name,
            "label": info.label,
            "agency": info.agency,
            "notice": info.notice,
            "synced_at": st["last_ok"],
            "total": total,
            "items": [
                {"title": r.title, "published": r.published, "url": r.url,
                 "fields": [list(f) for f in r.fields]}
                for r in items
            ],
        })  # fmt: skip
    return panels


def _is_public(path: str) -> bool:
    return path in PUBLIC_PATHS or path.startswith("/static/")


def create_app(ctx: AppContext) -> FastAPI:
    app = FastAPI(title="샅샅", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    with ctx.lock:
        auth.ensure_schema(ctx.conn)
        ocr_schema(ctx.conn)
        fig_schema(ctx.conn)
        updates.ensure_schema(ctx.conn)

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        path = request.url.path
        authz = request.headers.get("authorization", "")
        if authz[:7].lower() == "bearer ":
            # 서비스 토큰(D-45): 쿠키가 아니므로 CSRF 머리글 불필요. 틀리면 쿠키로 넘어가지 않음
            with ctx.lock:
                svc = auth.get_service_session(
                    ctx.conn, authz[7:].strip(), request.headers.get("x-on-behalf-of")
                )
            if svc is None:
                resp: Response = JSONResponse({"detail": "인증이 필요합니다."}, status_code=401)
            else:
                request.state.session = svc
                resp = await call_next(request)
        elif request.method not in ("GET", "HEAD") and request.headers.get(CSRF_HEADER) != "1":
            resp = JSONResponse({"detail": "잘못된 요청입니다."}, status_code=403)
        elif _is_public(path):
            resp = await call_next(request)
        else:
            with ctx.lock:
                session = auth.get_session(ctx.conn, request.cookies.get(COOKIE))
            if session is None:
                if path.startswith(("/api/", "/img/")):
                    resp = JSONResponse({"detail": "로그인이 필요합니다."}, status_code=401)
                else:
                    resp = RedirectResponse("/login", status_code=303)
            else:
                request.state.session = session
                resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp

    def session_of(request: Request) -> auth.Session:
        return request.state.session

    def limit(request: Request, kind: str) -> None:
        s = session_of(request)
        if s.is_service:
            kind = f"svc_{kind}"
        if not ctx.limiter.allow(s.username, kind):
            raise HTTPException(429, "요청이 너무 많습니다. 잠시 뒤에 다시 시도하세요.")

    # ───────── 화면 ─────────

    @app.get("/login", include_in_schema=False)
    def login_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "login.html")

    # 검색·원본 화면의 HTML은 자료가 없는 껍데기 → no-store 대신 no-cache. no-store면 브라우저가
    # '뒤로 가기' 때 메모리에 둔 화면(결과·답변·썸네일)을 버리고 처음부터 다시 불러온다.
    # 자료(API·이미지)는 그대로 no-store. 로그아웃 뒤 뒤로 가기는 search.js가 세션을 다시 확인
    SHELL_CACHE = {"Cache-Control": "private, no-cache"}

    @app.get("/", include_in_schema=False)
    def index_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers=SHELL_CACHE)

    @app.get("/view", include_in_schema=False)
    def view_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "view.html", headers=SHELL_CACHE)

    # ───────── 인증 ─────────

    @app.post("/api/login")
    def api_login(body: LoginBody, request: Request) -> JSONResponse:
        with ctx.lock:
            try:
                token, session = auth.login(ctx.conn, body.username, body.password, _ip(request))
            except auth.AuthError as e:
                code = 429 if isinstance(e, auth.LockedError) else 401
                return JSONResponse({"detail": str(e)}, status_code=code)
        resp = JSONResponse({"username": session.username})
        resp.set_cookie(
            COOKIE, token, max_age=auth.ABSOLUTE_TIMEOUT, httponly=True, secure=True,
            samesite="strict", path="/",
        )  # fmt: skip
        return resp

    @app.post("/api/logout")
    def api_logout(request: Request) -> JSONResponse:
        s = session_of(request)
        with ctx.lock:
            auth.logout(ctx.conn, s)
            auth.audit(ctx.conn, s.username, "logout", None, _ip(request))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return resp

    @app.get("/api/me")
    def api_me(request: Request) -> dict:
        s = session_of(request)
        p = ctx.provider
        return {
            "username": s.username,
            "is_admin": s.is_admin,
            "external_models_enabled": ctx.settings.external_models_enabled,
            "domain_pack": ctx.settings.domain_pack,
            "documents": len(p.titles),
            "vectors": p.vectors.model_id if p.vectors is not None else None,
            "answer_model": ctx.chat.model_id if ctx.chat is not None else None,
            "pack_title": ctx.pack_title,
            "examples": list(ctx.examples),
            "voice": ctx.stt is not None,
            "photo": ctx.chat is not None and not ctx.chat.is_external,
        }

    @app.get("/api/history")
    def api_history(request: Request) -> dict:
        """본인의 최근 검색어 (감사 로그에서, 다른 사용자 것은 보이지 않음)."""
        s = session_of(request)
        with ctx.lock:
            rows = ctx.conn.execute(
                "SELECT target, MAX(ts) FROM audit_log WHERE username=? AND action='search' "
                "AND target IS NOT NULL GROUP BY target ORDER BY MAX(ts) DESC LIMIT ?",
                (s.username, HISTORY_MAX),
            ).fetchall()
        return {"items": [{"q": q, "ts": ts} for q, ts in rows]}

    # ───────── 검색·열람 ─────────

    @app.get("/api/search")
    def api_search(
        request: Request,
        q: str = Query(min_length=1, max_length=300),
        k: int = Query(20, ge=1, le=50),
        mode: str = Query("hybrid", pattern="^(hybrid|keyword)$"),
    ) -> dict:
        s = session_of(request)
        limit(request, "search")
        key = (s.username, q.strip(), mode, k)
        with ctx.lock:
            cached = _cache_get(ctx.search_cache, key)
        if cached is not None:
            # 원본을 보고 돌아온 것: 같은 결과 그대로
            # (새 검색이 아니라 감사 로그·이력에 다시 남기지 않음)
            return cached | {"cached": True}
        req = SearchRequest(q, k=k, vectors=mode == "hybrid")
        with ctx.lock:
            expanded = ctx.provider.expand(q)
            hits = ctx.provider.search(req)
            dates = {h.doc_id: ctx.provider.date_fields(h.doc_id) for h in hits}
            auth.audit(ctx.conn, s.username, "search", q, _ip(request))
        reranked = any(h.rerank_score is not None for h in hits)
        payload = {
            "query": q,
            "mode": mode,
            "expanded_terms": sorted({m.canonical for m in expanded.matches}),
            "variant_terms": list(dict.fromkeys(v for _, v in expanded.variants)),
            "hits": [
                {
                    "rank": h.rank,
                    "doc_id": h.doc_id,
                    "title": h.title,
                    "page_no": h.page_no,
                    "snippet": h.snippet,
                    "snippet_source": h.snippet_source,
                    # 재정렬 점수가 낮으면 화면에서 '관련 낮을 수 있음'으로 접는다 (D-35).
                    # 재정렬 범위(상위 30쪽) 밖이라 점수가 없는 결과도 접는다
                    "low": reranked and (h.rerank_score is None or h.rerank_score < LOW_RELEVANCE),
                    "thumb": f"/img/{h.image_ids[1]}" if len(h.image_ids) > 1 else None,
                    "group": ctx.group_of.get(h.doc_id, h.doc_id),
                }
                | dates[h.doc_id]  # 문서 날짜·출처 (D-46)
                for h in hits
            ],
            "groups": _group_members(ctx, {h.doc_id for h in hits}),
            "external": _external_panels(ctx, q, expanded),  # 리콜 등 별도 패널 (로컬 DB만)
            "cached": False,
        }
        with ctx.lock:
            _cache_put(ctx.search_cache, key, payload)
        return payload

    def _answer_start(body: AnswerBody, request: Request) -> tuple[tuple, dict | None, list]:
        """(보관 키, 보관된 답 또는 None, 근거 묶음). 로그인·속도 제한·감사 로그 포함."""
        s = session_of(request)
        limit(request, "answer")
        if ctx.chat is None:
            raise HTTPException(503, "답변 모델이 꺼져 있습니다.")
        key = (s.username, body.q.strip(), body.mode)
        with ctx.lock:
            cached = _cache_get(ctx.answer_cache, key)
            if cached is not None:  # 돌아온 것: 다시 만들지 않음 (감사 로그는 처음 요청 때 남김)
                return key, cached | {"cached": True}, []
            # 답변 근거는 재정렬 없이 (재정렬하면 화재 답변 근거 정확도 100 → 95%, D-35)
            hits = ctx.provider.search(
                SearchRequest(
                    body.q, k=ANSWER_EVIDENCE_HITS, vectors=body.mode == "hybrid", rerank=False
                )
            )
            evidence = build_evidence(ctx.conn, hits, group_of=ctx.group_of, question=body.q)
            auth.audit(ctx.conn, s.username, "answer", body.q, _ip(request))
        return key, None, evidence

    def _answer_payload(key: tuple, q: str, res: Any) -> dict:
        thumbs: dict[tuple[str, int], str] = {}
        with ctx.lock:
            dates = {e.doc_id: ctx.provider.date_fields(e.doc_id) for e in res.cited}
            for e in res.cited:
                row = ctx.conn.execute(
                    "SELECT thumb_id FROM pages WHERE sha256=? AND page_no=?", (e.doc_id, e.page_no)
                ).fetchone()
                if row:
                    thumbs[(e.doc_id, e.page_no)] = f"/img/{row[0]}"
        payload = {
            "query": q,
            "found": res.found,
            "not_found_text": NOT_FOUND,
            "model": res.model,
            "error": res.error,
            "seconds": round(res.seconds, 1),
            "sentences": [
                {"text": x.text, "evidence": list(x.evidence), "kind": x.kind}
                for x in res.sentences
            ],
            "evidence": [
                {
                    "n": e.n,
                    "doc_id": e.doc_id,
                    "page_no": e.page_no,
                    "title": e.title,
                    "thumb": thumbs.get((e.doc_id, e.page_no)),
                }
                | dates[e.doc_id]  # 문서 날짜·출처 (D-46)
                for e in res.cited
            ],  # fmt: skip
            # 답변과 함께 크게 보여 줄 근거: 가장 많은 문장이 인용한 쪽 (같으면 앞 번호)
            "lead": _lead_evidence([list(x.evidence) for x in res.sentences]),
            "cached": False,
        }
        if not res.error:  # 모델 오류는 보관하지 않는다 (다시 시도하면 될 수 있으므로)
            with ctx.lock:
                _cache_put(ctx.answer_cache, key, payload)
        return payload

    @app.post("/api/photo-query")
    async def api_photo_query(request: Request) -> dict:
        """사진으로 검색 (D-44): 사진 → 로컬 AI가 만든 검색어.

        사진은 메모리에서만 다루고 저장·로그에 남기지 않는다(감사 로그엔 '사진 질의' 사실만).
        검색은 이 검색어로 따로 한다(그때 감사 로그)."""
        s = session_of(request)
        limit(request, "photo")
        if ctx.chat is None or ctx.chat.is_external:
            raise HTTPException(503, "사진 검색에 쓸 AI 모델이 꺼져 있습니다.")
        size = int(request.headers.get("content-length") or 0)
        if size > MAX_PHOTO_BYTES:
            raise HTTPException(413, "사진이 너무 큽니다.")
        data = await request.body()
        if not data or len(data) > MAX_PHOTO_BYTES:
            raise HTTPException(413 if data else 400, "사진이 비었거나 너무 큽니다.")
        chat = ctx.chat

        def run() -> Any:
            image = normalize_photo(data)
            with ctx.gpu_lock:  # 답변 생성과 같은 모델 — 한 번에 하나
                return photo_query(chat, image, pack_hint=ctx.photo_prompt)

        try:
            res = await run_in_threadpool(run)
        except PhotoError as e:
            raise HTTPException(400, str(e)) from None
        except ModelError:
            raise HTTPException(503, "사진을 읽지 못했습니다. 잠시 뒤 다시 시도하세요.") from None
        with ctx.lock:
            auth.audit(ctx.conn, s.username, "photo", None, _ip(request))
        return {"query": res.query, "kind": res.kind, "seconds": round(res.seconds, 1)}

    @app.post("/api/transcribe")
    async def api_transcribe(request: Request) -> dict:
        """검색창 마이크: 녹음(브라우저가 압축한 webm·mp4 등) → 글. 이 PC에서만 인식하고,
        음성은 메모리에서만 다룬다(저장·로그 없음). 검색은 이 글로 따로 한다(그때 감사 로그)."""
        session_of(request)
        limit(request, "voice")
        if ctx.stt is None:
            raise HTTPException(503, "음성 인식이 꺼져 있습니다.")
        size = int(request.headers.get("content-length") or 0)
        if size > MAX_AUDIO_BYTES:
            raise HTTPException(413, "녹음이 너무 깁니다.")
        audio = await request.body()
        if not audio or len(audio) > MAX_AUDIO_BYTES:
            raise HTTPException(413 if audio else 400, "녹음이 비었거나 너무 깁니다.")
        try:
            text = await run_in_threadpool(ctx.stt.transcribe, audio)
        except ModelError as e:
            raise HTTPException(422, str(e)) from None
        return {"text": text}

    @app.post("/api/answer")
    def api_answer(body: AnswerBody, request: Request) -> dict:
        """근거 기반 답변. 검색 결과 화면과 따로 불러 검색이 답변 생성을 기다리지 않게 한다."""
        key, cached, evidence = _answer_start(body, request)
        if cached is not None:
            return cached
        with ctx.gpu_lock:  # 모델 호출은 DB 잠금 밖에서 (검색·열람이 기다리지 않게)
            res = answer_from_evidence(body.q, evidence, ctx.chat, pack_prompt=ctx.answer_prompt)
        return _answer_payload(key, body.q, res)

    @app.post("/api/answer/stream")
    def api_answer_stream(body: AnswerBody, request: Request) -> StreamingResponse:
        """답변을 만들어지는 대로 (줄마다 JSON). 검증을 마친 문장만 {"type": "sentence"}로
        하나씩, 끝에 /api/answer와 같은 최종 답 {"type": "done"}. 생성은 따로 도는 일꾼이
        끝까지 하고 보관한다 — 브라우저가 중간에 떠나도 다음 요청은 보관된 답을 받는다."""
        key, cached, evidence = _answer_start(body, request)
        by_n = {e.n: e for e in evidence}

        def line(obj: dict) -> bytes:
            return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")

        if cached is not None:
            return StreamingResponse(
                iter([line(cached | {"type": "done"})]), media_type="application/x-ndjson"
            )
        out: queue.Queue = queue.Queue()
        chat = ctx.chat

        def work() -> None:
            try:
                with ctx.gpu_lock:
                    for ev in answer_stream(body.q, evidence, chat, pack_prompt=ctx.answer_prompt):
                        if isinstance(ev, Sentence):
                            cites = [{"n": n, "doc_id": by_n[n].doc_id, "title": by_n[n].title,
                                      "page_no": by_n[n].page_no} for n in ev.evidence]  # fmt: skip
                            out.put({"type": "sentence", "text": ev.text, "kind": ev.kind,
                                     "evidence": list(ev.evidence), "cites": cites})  # fmt: skip
                        else:
                            out.put(_answer_payload(key, body.q, ev) | {"type": "done"})
            except Exception as e:  # noqa: BLE001 — 화면에는 오류 종류만
                out.put({"type": "done", "query": body.q, "found": False, "error": type(e).__name__,
                         "not_found_text": NOT_FOUND, "sentences": [], "evidence": [], "lead": None,
                         "seconds": 0, "cached": False})  # fmt: skip
            finally:
                out.put(None)

        threading.Thread(target=work, daemon=True).start()

        def gen() -> Any:
            while (item := out.get()) is not None:
                yield line(item)

        return StreamingResponse(gen(), media_type="application/x-ndjson")

    @app.get("/api/page/{doc_id}/{page_no}")
    def api_page(
        request: Request,
        doc_id: str,
        page_no: int,
        q: str = Query("", max_length=300),
        hits: str = Query("", max_length=400, pattern=r"^[\d,]*$"),
    ) -> dict:
        """원본 확인 화면 한 쪽. q(검색어)가 오면 맞는 줄·이 쪽을 인용한 답변 문장도,
        hits(검색에 걸린 쪽 번호 목록)가 오면 그 쪽들의 썸네일도 돌려준다."""
        s = session_of(request)
        limit(request, "page")
        if not _SHA_RE.fullmatch(doc_id) or page_no < 1:
            raise HTTPException(404, "없는 페이지입니다.")
        hit_nos = sorted({int(x) for x in hits.split(",") if x})[:HIT_PAGES_MAX]
        with ctx.lock:
            live = ctx.conn.execute(
                "SELECT 1 FROM files WHERE sha256=? AND status='done' LIMIT 1", (doc_id,)
            ).fetchone()
            page = ctx.conn.execute(
                "SELECT image_id, width, height FROM pages WHERE sha256=? AND page_no=?",
                (doc_id, page_no),
            ).fetchone()
            if not live or not page:
                raise HTTPException(404, "없는 페이지입니다.")
            count = ctx.conn.execute(
                "SELECT page_count FROM renditions WHERE sha256=?", (doc_id,)
            ).fetchone()[0]
            text = ctx.conn.execute(
                "SELECT text, notes FROM page_texts WHERE sha256=? AND page_no=?",
                (doc_id, page_no),
            ).fetchone()
            ocr = page_ocr_info(ctx.conn, doc_id, page_no)
            doc_dates = ctx.provider.date_fields(doc_id)
            lo = max(1, page_no - PAGE_STRIP)
            strip = ctx.conn.execute(
                "SELECT page_no, thumb_id FROM pages WHERE sha256=? AND page_no BETWEEN ? AND ? "
                "ORDER BY page_no",
                (doc_id, lo, lo + PAGE_STRIP * 2),
            ).fetchall()
            fig = ctx.conn.execute(
                "SELECT text FROM page_figs WHERE sha256=? AND page_no=? AND text != ''",
                (doc_id, page_no),
            ).fetchone()
            hit_pages = (
                ctx.conn.execute(
                    "SELECT page_no, thumb_id FROM pages WHERE sha256=? AND page_no IN "
                    f"({','.join('?' * len(hit_nos))}) ORDER BY page_no",
                    (doc_id, *hit_nos),
                ).fetchall()
                if hit_nos
                else []
            )
            name = ctx.conn.execute(
                "SELECT MIN(rel_path) FROM files WHERE sha256=? AND status='done'", (doc_id,)
            ).fetchone()[0]
            # 이 쪽을 인용한 답변 문장: 이미 만든 답변(보관분)에서만. 여기서 새로 만들지 않는다.
            cited: list[dict] = []
            for key, (ts, ans) in ctx.answer_cache.items() if q.strip() else ():
                if key[0] != s.username or key[1] != q.strip():
                    continue
                if time.monotonic() - ts >= CACHE_SECONDS:
                    continue
                ns = {
                    e["n"] for e in ans["evidence"]
                    if e["doc_id"] == doc_id and e["page_no"] == page_no
                }  # fmt: skip
                cited = [
                    {"text": x["text"], "kind": x["kind"], "n": sorted(ns & set(x["evidence"]))}
                    for x in ans["sentences"]
                    if ns & set(x["evidence"])
                ]
                break
            auth.audit(ctx.conn, s.username, "view", f"{doc_id}:{page_no}", _ip(request))
        page_text = text[0] if text else ""
        matches: list[dict] = []
        expand = getattr(ctx.provider, "expand", None)
        if q.strip() and expand is not None:
            weights = expand(q.strip()).weights
            # 그림 설명은 바로 아래 칸에 따로 보이므로 여기서는 원문·OCR만
            searchable = "\n".join(t for t in (page_text, (ocr or {}).get("text") or "") if t)
            matches = _matched_lines(searchable, weights)
        variants = next(iter(_group_members(ctx, {doc_id}).values()), [])
        return {
            "doc_id": doc_id,
            "title": ctx.provider.titles.get(doc_id, ""),
            "page_no": page_no,
            "page_count": count,
            "image": f"/img/{page[0]}",
            "width": page[1],
            "height": page[2],
            "text": page_text,
            "notes": (text[1] or "") if text else "",
            "ocr": ocr,  # AI 판독 결과 (원문 아님) 또는 null
            "figure": fig[0] if fig else None,  # AI 그림 설명 (원문 아님) 또는 null
            "matches": matches,
            "cited": cited,
            "hit_pages": [{"page_no": n, "thumb": f"/img/{t}"} for n, t in hit_pages],
            "doc": {
                "name": Path(name or "").name,
                "fmt": Path(name or "").suffix.lstrip(".").upper(),
                "variants": [v for v in variants if v["doc_id"] != doc_id],
            },
            **doc_dates,  # 문서 날짜·출처 (D-46)
            "strip": [{"page_no": n, "thumb": f"/img/{t}"} for n, t in strip],
            "prev": page_no - 1 if page_no > 1 else None,
            "next": page_no + 1 if page_no < count else None,
        }

    @app.get("/img/{image_id}")
    def img(request: Request, image_id: str) -> Response:
        limit(request, "image")
        if not is_valid_blob_id(image_id):
            raise HTTPException(404, "없는 이미지입니다.")
        with ctx.lock:
            # 등록된 페이지 이미지·썸네일만 (PDF·원본 등 다른 저장물은 이 경로로 못 연다)
            row = ctx.conn.execute(
                "SELECT p.image_id=? FROM pages p JOIN files f ON f.sha256 = p.sha256 "
                "AND f.status='done' WHERE p.image_id=? OR p.thumb_id=? LIMIT 1",
                (image_id, image_id, image_id),
            ).fetchone()
        if not row:
            raise HTTPException(404, "없는 이미지입니다.")
        data = ctx.storage.blobs.get(image_id)
        if row[0] and ctx.settings.watermark:  # 큰 쪽 이미지에만 열람자·시각 (썸네일은 그대로)
            mark = f"{session_of(request).username} · {time.strftime('%Y-%m-%d %H:%M')}"
            data = stamp(data, mark)
        # 워터마크에 시각이 들어가므로 브라우저가 오래 보관하지 않게
        return Response(data, media_type="image/webp", headers={"Cache-Control": "no-store"})

    # ───────── 관리 ─────────

    def admin_only(request: Request) -> auth.Session:
        s = session_of(request)
        if not s.is_admin:
            raise HTTPException(403, "관리자만 볼 수 있습니다.")
        return s

    @app.get("/admin", include_in_schema=False)
    def admin_page(request: Request) -> FileResponse:
        admin_only(request)
        return FileResponse(STATIC_DIR / "admin.html")

    @app.get("/api/admin/status")
    def admin_status(request: Request) -> dict:
        s = admin_only(request)
        with ctx.lock:
            by_status = dict(
                ctx.conn.execute("SELECT status, COUNT(*) FROM files GROUP BY status").fetchall()
            )
            auth.audit(ctx.conn, s.username, "admin", "status", _ip(request))
        return {"files": by_status}

    @app.get("/api/admin/update")
    def admin_update_status(request: Request) -> dict:
        """갱신 상태: 실행 중인 것·최근 기록·자료 현황(숫자만)·다음 자동 갱신 시각."""
        admin_only(request)
        with ctx.lock:
            running = updates.current(ctx.conn)
            recent = updates.recent(ctx.conn, ADMIN_RECENT_RUNS)
            by_status = dict(
                ctx.conn.execute("SELECT status, COUNT(*) FROM files GROUP BY status").fetchall()
            )
            docs = ctx.conn.execute(
                "SELECT COUNT(DISTINCT sha256) FROM files WHERE status='done'"
            ).fetchone()[0]
            ocr = ocr_summary(ctx.conn)
            figs = fig_summary(ctx.conn)
        return {
            "running": running.to_json() if running else None,
            "recent": [r.to_json() for r in recent],
            "files": by_status,
            "documents": docs,
            "ocr": ocr,
            "figures": figs,
            "loaded_run": ctx.loaded_run,
            "schedule": ctx.settings.update_time,
        }

    @app.post("/api/admin/update")
    def admin_update_start(request: Request) -> JSONResponse:
        s = admin_only(request)
        with ctx.lock:
            if updates.current(ctx.conn) is not None:
                return JSONResponse({"detail": "이미 갱신 중입니다."}, status_code=409)
            auth.audit(ctx.conn, s.username, "admin", "update", _ip(request))
        if ctx.update_launcher is None:
            raise HTTPException(503, "이 서버에서는 갱신을 시작할 수 없습니다.")
        ctx.update_launcher(ctx)
        return JSONResponse({"ok": True}, status_code=202)

    def names_of(shas: set[str]) -> dict[str, str]:
        """문서 ID → 원본 파일 경로 (관리 화면에만 보인다. 로그에는 남기지 않는다)."""
        if not shas:
            return {}
        return dict(
            ctx.conn.execute(
                "SELECT sha256, MIN(rel_path) FROM files WHERE sha256 IN "
                f"({','.join('?' * len(shas))}) GROUP BY sha256",
                tuple(shas),
            ).fetchall()
        )

    @app.get("/api/admin/problems")
    def admin_problems(request: Request) -> dict:
        """점검 목록: 처리 실패, 품질 의심(변환 표시), OCR 교차 확인 일치도 낮은 쪽."""
        s = admin_only(request)
        with ctx.lock:
            failures = list_failures(ctx.conn)
            quality = ctx.conn.execute(
                "SELECT f.sha256, MIN(f.rel_path), f.format, r.page_count, r.native_pages, r.flags "
                "FROM files f JOIN renditions r ON r.sha256 = f.sha256 "
                "WHERE f.status='done' AND r.flags != '[]' GROUP BY f.sha256 ORDER BY MIN(f.id)"
            ).fetchall()
            low = low_agreement_pages(ctx.conn, ADMIN_LIST_MAX)
            low_names = names_of({sha for sha, _, _ in low})
            auth.audit(ctx.conn, s.username, "admin", "problems", _ip(request))
        return {
            "failures": [
                {"path": f.rel_path, "format": f.format, "error": f.error or ""}
                for f in failures[:ADMIN_LIST_MAX]
            ],
            "failures_total": len(failures),
            "quality": [
                {
                    "doc_id": sha,
                    "path": path,
                    "format": fmt,
                    "pages": pages,
                    "native_pages": native,
                    "flags": json.loads(flags),
                }
                for sha, path, fmt, pages, native, flags in quality[:ADMIN_LIST_MAX]
            ],  # fmt: skip
            "quality_total": len(quality),
            "ocr_low": [
                {"doc_id": sha, "path": low_names.get(sha, ""), "page_no": page, "agreement": agree}
                for sha, page, agree in low
            ],  # fmt: skip
        }

    @app.get("/api/admin/groups")
    def admin_groups(request: Request) -> dict:
        """같은 내용 묶음(큰 것부터)과 사람이 푼 기록."""
        admin_only(request)
        with ctx.lock:
            groups = load_groups(ctx.conn)
            splits = list_splits(ctx.conn)
            pages = dict(ctx.conn.execute("SELECT sha256, page_count FROM renditions").fetchall())
            names = names_of(set(groups) | {x for pair in splits for x in pair})
        members: dict[str, list[str]] = {}
        for sha, gid in groups.items():
            members.setdefault(gid, []).append(sha)

        def doc(sha: str) -> dict:
            path = names.get(sha, "")
            return {"doc_id": sha, "path": path, "fmt": Path(path).suffix.lstrip(".").upper(),
                    "pages": pages.get(sha)}  # fmt: skip

        ordered = sorted(members.values(), key=lambda m: (-len(m), names.get(min(m), "")))
        split_docs = sorted({x for pair in splits for x in pair}, key=lambda x: names.get(x, ""))
        return {
            "groups": [
                [doc(s) for s in sorted(m, key=lambda x: names.get(x, ""))] for m in ordered
            ],  # fmt: skip
            "split_docs": [doc(s) for s in split_docs],
        }

    def regroup(username: str, action: str, sha: str, request: Request) -> dict:
        with ctx.lock:
            if not ctx.conn.execute(
                "SELECT 1 FROM files WHERE sha256=? AND status='done'", (sha,)
            ).fetchone():
                raise HTTPException(404, "없는 문서입니다.")
            n = split_out(ctx.conn, sha) if action == "split" else unsplit(ctx.conn, sha)
            rep = rebuild_groups(ctx.conn, ctx.doc_code)
            ctx.group_of = load_groups(ctx.conn)
            ctx.search_cache.clear()  # 묶음이 바뀐 결과 화면을 다시 만들게
            ctx.answer_cache.clear()
            auth.audit(ctx.conn, username, "admin", f"{action}:{sha}", _ip(request))
        return {"pairs": n, "groups": rep.groups, "grouped_docs": rep.grouped_docs}

    @app.post("/api/admin/groups/split")
    def admin_group_split(body: DocBody, request: Request) -> dict:
        """문서 하나를 지금 묶음에서 뺀다 ('같은 내용이 아님')."""
        return regroup(admin_only(request).username, "split", body.doc_id, request)

    @app.post("/api/admin/groups/unsplit")
    def admin_group_unsplit(body: DocBody, request: Request) -> dict:
        """빼기를 되돌린다 (다시 자동 판정에 맡김)."""
        return regroup(admin_only(request).username, "unsplit", body.doc_id, request)

    @app.get("/api/admin/standby")
    def admin_standby(request: Request) -> dict:
        """AI 모델 대기 시간: 지금 값과 고를 수 있는 값."""
        admin_only(request)
        with ctx.lock:
            value = standby.get(ctx.conn)
        return {
            "value": value,
            "choices": [{"value": k, "label": v[0]} for k, v in standby.CHOICES.items()],
        }

    @app.post("/api/admin/standby")
    def admin_standby_set(body: StandbyBody, request: Request) -> dict:
        s = admin_only(request)
        if body.value not in standby.CHOICES:
            raise HTTPException(400, "알 수 없는 대기 시간입니다.")
        with ctx.lock:
            standby.put(ctx.conn, body.value)
            auth.audit(ctx.conn, s.username, "admin", f"standby {body.value}", _ip(request))
        embedder = getattr(ctx.provider, "embedder", None)
        standby.apply(body.value, chat=ctx.chat, embedder=embedder, stt=ctx.stt)
        if body.value != standby.DEFAULT:  # 저장하자마자 미리 올려 둔다
            standby.warm_in_background(chat=ctx.chat, embedder=embedder)
        return {"value": body.value}

    @app.get("/api/admin/sources")
    def admin_sources(request: Request) -> dict:
        """외부 자료 연계(팩 pack.yaml sources) 상태: 저장 건수, 마지막 동기화, 오류."""
        admin_only(request)
        infos = {i.name: i for i in ctx.source_infos}
        out = []
        for n in ctx.sources:
            info = infos.get(n, SourceInfo(n))
            with ctx.lock:
                st = ext_store.status(ctx.conn, n)
            out.append({
                "name": n, "label": info.label, "agency": info.agency,
                "load_error": info.error,
                "status": "synced" if st["last_ok"] else "not_synced",
            } | st)  # fmt: skip
        return {"sources": out}

    return app


def launch_update(ctx: AppContext) -> None:
    """`cli update --trigger button`을 별도 프로세스로 (서버와 따로 돈다, 창·출력 없음).
    갱신 기록은 그 프로세스가 DB에 남기고, 서버는 끝난 갱신을 보고 색인을 다시 읽는다."""
    s = ctx.settings
    cmd = [sys.executable, "-m", "satsat.cli", "--data-dir", str(s.data_dir), "update",
           "--trigger", "button", "--pack", s.domain_pack]  # fmt: skip
    if s.embedder:
        cmd += ["--embedder", s.embedder]
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    subprocess.Popen(  # noqa: S603 — 고정된 인자, 셸 없음
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags, cwd=str(Path(__file__).resolve().parents[3]),
    )  # fmt: skip


def reload_if_updated(ctx: AppContext) -> bool:
    """끝난 갱신이 지금 올린 색인보다 새로우면 색인을 다시 읽어 바꿔 끼운다. 바꿨으면 True."""
    with ctx.lock:
        latest = updates.last_finished_id(ctx.conn)
    if latest <= ctx.loaded_run or ctx.index_loader is None:
        return False
    ctx.index_loader(ctx)
    with ctx.lock:
        ctx.loaded_run = latest
        ctx.search_cache.clear()  # 예전 색인으로 만든 결과는 버린다
        ctx.answer_cache.clear()
    return True


def start_index_watcher(ctx: AppContext, every: float = RELOAD_CHECK_SECONDS) -> threading.Thread:
    """뒤에서 주기적으로 갱신 완료를 확인해 색인을 다시 읽는다 (서버 재시작 불필요)."""

    def loop() -> None:
        while True:
            time.sleep(every)
            try:
                reload_if_updated(ctx)
            except Exception as e:  # 다시 읽기에 실패해도 지금 색인으로 계속 서비스
                print(f"색인 다시 읽기 실패: {type(e).__name__}", flush=True)

    t = threading.Thread(target=loop, name="index-watcher", daemon=True)
    t.start()
    return t


def build_context(settings: Settings, storage: Storage) -> AppContext:
    """색인을 메모리에 올린다 (BM25, 설정에 임베딩 키가 있으면 벡터도)."""
    from satsat.domain import load_pack
    from satsat.index import KoreanTokenizer, load_lexical
    from satsat.index.neardup import load_groups
    from satsat.index.vectors import load_vectors
    from satsat.models import make_embedder
    from satsat.search.variants import corpus_words
    from satsat.sources import load_sources

    conn = storage.connect()
    pack = load_pack(settings.domains_dir, settings.domain_pack)
    source_infos = load_sources(pack.root, pack.sources)
    tokenizer = KoreanTokenizer()
    embedder = make_embedder(settings.embedder) if settings.embedder else None
    if embedder is not None and hasattr(embedder, "query_on_cpu"):
        embedder.query_on_cpu = settings.query_embed_cpu  # 답변 모델이 GPU에서 밀려나지 않게
    reranker = None
    if settings.reranker and settings.reranker != "off":
        from satsat.models.base import ModelError
        from satsat.models.registry import make_reranker

        try:
            reranker = make_reranker(settings.reranker)
        except (ModelError, KeyError) as e:  # 모델이 없으면 재정렬 없이 서비스
            print(f"재정렬 모델을 쓸 수 없어 끕니다: {type(e).__name__}", flush=True)

    def load(loader_conn: sqlcipher3.Connection) -> tuple:
        """색인을 메모리에 올린다. 무거운 읽기는 loader_conn으로 (서비스 중 연결을 오래 안 잡게)."""
        lexical = load_lexical(loader_conn, tokenizer)
        vectors = None
        if embedder is not None:
            vectors = load_vectors(storage, loader_conn, settings.embedder, embedder)
        groups = load_groups(loader_conn)
        vocab = corpus_words(loader_conn)  # 표기 변형용 자료 낱말 (첫 검색이 기다리지 않게)
        external = load_external(loader_conn, source_infos)
        return lexical, vectors, groups, vocab, external

    def build_provider(
        target_conn: sqlcipher3.Connection, lexical: Any, vectors: Any, vocab: Any
    ) -> LocalSearchProvider:
        p = LocalSearchProvider(
            target_conn, lexical, pack.glossary, vectors=vectors, embedder=embedder,
            reranker=reranker,
        )  # fmt: skip
        p._vocab = vocab
        return p

    latest = updates.last_finished_id(conn)
    lexical, vectors, groups, vocab, external = load(conn)
    provider = build_provider(conn, lexical, vectors, vocab)

    def index_loader(ctx: AppContext) -> None:
        loader_conn = storage.connect()
        try:
            lexical, vectors, groups, vocab, external = load(loader_conn)
        finally:
            loader_conn.close()
        with ctx.lock:
            ctx.provider = build_provider(ctx.conn, lexical, vectors, vocab)
            ctx.group_of = groups
            ctx.external = external
        print(f"색인을 다시 읽었습니다 (문서 {len(ctx.provider.titles)}건).", flush=True)

    chat = None
    if settings.answer_model.lower() != "off":
        from satsat.models import make_chat

        chat = make_chat(settings, settings.answer_model)  # 외부 모델은 설정이 꺼져 있으면 예외
    stt = None
    if settings.stt and settings.stt != "off":
        from satsat.models.base import ModelError
        from satsat.models.registry import make_stt

        try:  # 분야 용어(팩 용어 사전)를 인식 힌트로 — 엔진은 분야를 모르고 사전만 읽는다
            hot = ", ".join(t.canonical for t in pack.glossary.terms)
            stt = make_stt(settings.stt, hotwords=hot)  # 모델은 마이크를 처음 쓸 때 올린다
        except (ModelError, KeyError) as e:
            print(f"음성 인식을 쓸 수 없어 끕니다: {type(e).__name__}", flush=True)
    ctx = AppContext(
        settings,
        storage,
        conn,
        provider,
        chat=chat,
        answer_prompt=pack.prompts.get("answer", ""),
        photo_prompt=pack.prompts.get("photo", ""),
        examples=pack.examples,
        stt=stt,
        pack_title=pack.title,
        group_of=groups,
        doc_code=pack.doc_code,
        sources=pack.sources,
        source_infos=source_infos,
        external=external,
        glossary=pack.glossary,
        loaded_run=latest,
        update_launcher=launch_update,
        index_loader=index_loader,
    )
    # AI 모델 대기 시간 (관리 화면) — 길게 해 두었으면 서버를 켤 때 미리 올린다
    keep = standby.get(conn)
    standby.apply(keep, chat=chat, embedder=embedder, stt=stt)
    if keep != standby.DEFAULT:
        standby.warm_in_background(chat=chat, embedder=embedder)
    # '계속'이면 Ollama가 재시작돼 모델이 내려가도 다시 올린다 (관리 화면에서 바꾸면 바로 반영)
    standby.keep_warm_forever(chat=chat, embedder=embedder)
    return ctx


def __getattr__(name: str) -> Any:
    """`uvicorn satsat.web.app:app` 용: 처음 참조할 때 환경 변수 설정으로 앱을 만든다."""
    if name == "app":
        from satsat.cli import open_storage
        from satsat.config import load_settings

        settings = load_settings()
        return create_app(build_context(settings, open_storage(settings)))
    raise AttributeError(name)
