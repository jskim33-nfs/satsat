"use strict";
// 공통: API 호출(로그인 만료 시 로그인 화면으로), 상단 사용자·외부 모델 표시, 로그아웃
async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: "same-origin", ...opts });
  if (res.status === 401) {
    location.href = "/login";
    throw new Error("로그인이 필요합니다.");
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "요청 실패");
  return body;
}

async function initHeader() {
  const me = await api("/api/me");
  document.getElementById("user").textContent = me.username + (me.is_admin ? " (관리자)" : "");
  const ext = document.getElementById("ext-status");
  // 외부 AI(OpenAI·Anthropic)로 자료를 보내는 기능의 상태 — 켜지면 항상 눈에 띄게 (SECURITY 4절)
  ext.textContent = me.external_models_enabled ? "외부 모델 켜짐" : "자료 외부 전송 없음";
  ext.title = me.external_models_enabled
    ? "외부 AI 모델이 켜져 있습니다. 허용된 자료만 외부로 보낼 수 있습니다."
    : "검색·답변·판독을 모두 이 PC 안의 모델로 처리합니다. 질문과 자료가 밖으로 나가지 않습니다.";
  ext.classList.toggle("warn", me.external_models_enabled);
  // 관리자에게만 관리 화면 링크 (서버도 관리자만 허용)
  const user = document.getElementById("user");
  if (me.is_admin && !document.getElementById("admin-link") && location.pathname !== "/admin") {
    const a = document.createElement("a");
    a.id = "admin-link";
    a.href = "/admin";
    a.className = "link";
    a.textContent = "관리";
    user.after(a);
  }
  document.getElementById("logout").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST", headers: { "X-Satsat": "1" } });
    location.href = "/login";
  });
  return me;
}
