"""서비스 토큰 (D-45): 다른 프로그램(PREP)이 API를 부를 때의 인증·감사 로그·제한."""

from __future__ import annotations

from tests.test_web import H, _login, client, ctx  # noqa: F401 (픽스처)

from satsat.security import auth


def _bearer(token: str, who: str | None = "kimprep") -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if who is not None:
        h["X-On-Behalf-Of"] = who
    return h


def test_issue_stores_only_hash(ctx) -> None:  # noqa: F811
    token = auth.issue_service_token(ctx.conn, "prep")
    assert token.startswith(auth.SERVICE_TOKEN_PREFIX) and len(token) > 40
    rows = ctx.conn.execute("SELECT token_hash FROM service_tokens").fetchall()
    assert rows and all(token not in r[0] for r in rows)  # 원문은 저장하지 않음
    again = auth.issue_service_token(ctx.conn, "prep")  # 다시 발급하면 예전 것은 무효
    assert again != token
    assert auth.get_service_session(ctx.conn, token, None) is None
    assert auth.get_service_session(ctx.conn, again, None).username == "svc:prep"
    for bad in ("", "Prep", "a", "프렙", "x" * 40):
        try:
            auth.issue_service_token(ctx.conn, bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_service_token_calls_api_and_is_audited(client, ctx) -> None:  # noqa: F811
    token = auth.issue_service_token(ctx.conn, "prep")
    r = client.get("/api/search?q=접근 제어", headers=_bearer(token))
    assert r.status_code == 200 and r.json()["hits"]
    me = client.get("/api/me", headers=_bearer(token)).json()
    assert me["username"] == "svc:prep/kimprep" and me["is_admin"] is False
    # POST도 CSRF 머리글 없이 (쿠키가 아니므로)
    r = client.post("/api/photo-query", content=b"zz", headers=_bearer(token))
    assert r.status_code == 503  # 인증은 통과(모델이 꺼져 있을 뿐)
    users = {u for (u,) in ctx.conn.execute("SELECT username FROM audit_log WHERE action='search'")}
    assert users == {"svc:prep/kimprep"}
    assert client.get("/api/search?q=접근", headers=_bearer(token, None)).status_code == 200


def test_bad_tokens_are_rejected(client, ctx) -> None:  # noqa: F811
    token = auth.issue_service_token(ctx.conn, "prep")
    for h in (
        _bearer("sst_fakefakefaketoken"),
        _bearer("not-a-token"),
        _bearer(token, "Bad Name!"),  # 요청자 이름이 규칙에 맞지 않음
        {"Authorization": "Bearer "},
    ):
        assert client.get("/api/me", headers=h).status_code == 401, h
    auth.revoke_service_token(ctx.conn, "prep")
    assert client.get("/api/me", headers=_bearer(token)).status_code == 401
    # 틀린 토큰이면 로그인 쿠키가 있어도 쿠키로 넘어가지 않는다
    _login(client)
    assert client.get("/api/me").status_code == 200
    assert client.get("/api/me", headers=_bearer("sst_fakefakefaketoken")).status_code == 401


def test_service_cannot_use_admin(client, ctx) -> None:  # noqa: F811
    token = auth.issue_service_token(ctx.conn, "prep")
    for path in ("/api/admin/status", "/api/admin/problems", "/api/admin/standby"):
        assert client.get(path, headers=_bearer(token)).status_code == 403, path


def test_service_rate_limit_is_separate(client, ctx) -> None:  # noqa: F811
    token = auth.issue_service_token(ctx.conn, "prep")
    ctx.limiter = auth.RateLimiter({"search": 1, "svc_search": 3})
    codes = [
        client.get(f"/api/search?q=지침{i}", headers=_bearer(token)).status_code for i in range(4)
    ]
    assert codes == [200, 200, 200, 429]
    _login(client)  # 사람 한도는 그대로
    assert client.get("/api/search?q=정책", headers=H).status_code == 200
    assert client.get("/api/search?q=정책2", headers=H).status_code == 429
