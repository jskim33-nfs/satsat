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
  ext.textContent = me.external_models_enabled ? "외부 모델: 켜짐" : "외부 모델: 꺼짐";
  ext.classList.toggle("warn", me.external_models_enabled);
  document.getElementById("logout").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST", headers: { "X-Satsat": "1" } });
    location.href = "/login";
  });
  return me;
}
