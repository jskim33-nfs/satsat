"use strict";
// 검색 화면 (D-24 ② 검색엔진형): 처음엔 가운데 검색창, 검색하면 답변 → 결과 목록 + 최근 검색.
// XSS 방지: 서버 값은 textContent로만 넣는다 (HTML 문자열로 넣지 않음).
const form = document.getElementById("search-form");
const qInput = document.getElementById("q");
const modeSel = document.getElementById("mode");
const landingForm = document.getElementById("landing-form");
const q0 = document.getElementById("q0");
const landing = document.getElementById("landing");
const resultsPage = document.getElementById("results-page");
const list = document.getElementById("results");
const summary = document.getElementById("summary");
const tpl = document.getElementById("hit-tpl");
const answerBox = document.getElementById("answer");
const answerStatus = document.getElementById("answer-status");
const answerBody = document.getElementById("answer-body");
const answerCites = document.getElementById("answer-cites");
const answerModel = document.getElementById("answer-model");
const historyList = document.getElementById("history");
let answerEnabled = false;
let answerSeq = 0; // 새 검색을 하면 늦게 온 이전 답변은 버린다

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function viewUrl(hit, n) {
  const back = encodeURIComponent(location.search);
  const cite = n ? `&n=${n}` : "";
  return `/view?doc=${hit.doc_id}&page=${hit.page_no}${cite}&back=${back}`;
}

function showHome(home) {
  document.body.classList.toggle("home", home);
  landing.hidden = !home;
  resultsPage.hidden = home;
}

async function runSearch(q, mode) {
  summary.textContent = "찾는 중…";
  list.replaceChildren();
  let data;
  try {
    data = await api(`/api/search?q=${encodeURIComponent(q)}&mode=${mode}&k=20`);
  } catch (e) {
    summary.textContent = e.message;
    return;
  }
  summary.replaceChildren();
  if (data.hits.length) {
    summary.append(el("b", "", `결과 ${data.hits.length}쪽`));
  } else {
    summary.append("자료에서 찾지 못했습니다");
  }
  if (data.expanded_terms.length) summary.append(` · 용어 사전으로 넓힘: ${data.expanded_terms.join(", ")}`);
  for (const h of data.hits) {
    const node = tpl.content.cloneNode(true);
    const url = viewUrl(h);
    node.querySelector(".thumb-link").href = url;
    const img = node.querySelector(".thumb");
    if (h.thumb) img.src = h.thumb;
    else img.remove();
    const title = node.querySelector(".hit-title");
    title.href = url;
    title.textContent = h.title || "(제목 없음)";
    node.querySelector(".pg").textContent = `${h.page_no}쪽`;
    node.querySelector(".snippet").textContent = h.snippet;
    node.querySelector(".ocr-badge").hidden = h.snippet_source !== "ocr";
    list.appendChild(node);
  }
}

function citeLink(e) {
  const a = el("a", "cite", String(e.n));
  a.href = viewUrl(e, e.n);
  a.title = `근거 ${e.n}: ${e.title} · ${e.page_no}쪽`;
  return a;
}

async function runAnswer(q, mode) {
  if (!answerEnabled) return;
  const seq = ++answerSeq;
  answerBox.hidden = false;
  answerBody.replaceChildren();
  answerCites.replaceChildren();
  answerStatus.textContent = "근거를 읽고 답변을 쓰는 중… (수십 초 걸릴 수 있습니다)";
  let data;
  try {
    data = await api("/api/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Satsat": "1" },
      body: JSON.stringify({ q, mode }),
    });
  } catch (e) {
    if (seq === answerSeq) answerStatus.textContent = `답변 실패: ${e.message}`;
    return;
  }
  if (seq !== answerSeq) return;
  if (!data.found) {
    answerStatus.textContent = data.error
      ? `답변을 만들지 못했습니다 (${data.error}). 아래 검색 결과를 직접 확인하세요.`
      : `${data.not_found_text} — 검색된 근거로는 이 질문에 답할 수 없습니다. 아래 결과를 직접 확인하세요.`;
    return;
  }
  answerStatus.textContent = data.cached ? "앞서 만든 답변" : `${data.seconds}초`;
  const byN = new Map(data.evidence.map((e) => [e.n, e]));
  for (const s of data.sentences) {
    const li = el("li", s.kind === "quote" ? "sent quote" : "sent summary");
    li.append(el("span", "kind", s.kind === "quote" ? "원문 인용" : "AI 요약"), el("span", "sent-text", s.text));
    for (const n of s.evidence) if (byN.has(n)) li.append(citeLink(byN.get(n)));
    answerBody.appendChild(li);
  }
  for (const e of data.evidence) {
    const row = el("a", "cite-row");
    row.href = viewUrl(e, e.n);
    if (e.thumb) {
      const img = el("img");
      img.src = e.thumb;
      img.alt = "";
      img.loading = "lazy";
      row.appendChild(img);
    }
    row.append(el("b", "", `[${e.n}]`), el("span", "", `${e.title || "(제목 없음)"} · ${e.page_no}쪽`));
    answerCites.appendChild(row);
  }
}

async function loadHistory() {
  let data;
  try {
    data = await api("/api/history");
  } catch (_) {
    return;
  }
  historyList.replaceChildren();
  if (!data.items.length) {
    historyList.append(el("li", "empty", "아직 검색한 내용이 없습니다."));
    return;
  }
  for (const it of data.items) {
    const a = el("a", "", it.q);
    a.href = `/?${new URLSearchParams({ q: it.q, mode: modeSel.value })}`;
    a.title = it.q;
    const li = el("li");
    li.append(a);
    historyList.append(li);
  }
}

function submitQuery(q) {
  q = q.trim();
  if (!q) return;
  const params = new URLSearchParams({ q, mode: modeSel.value });
  history.pushState(null, "", `/?${params}`);
  fromUrl();
}

form.addEventListener("submit", (ev) => { ev.preventDefault(); submitQuery(qInput.value); });
landingForm.addEventListener("submit", (ev) => { ev.preventDefault(); submitQuery(q0.value); });

// 원본 화면에서 돌아오면 보던 위치로 (스크롤 위치 숫자만 이 탭의 sessionStorage에)
const SCROLL_KEY = () => `satsat-scroll:${location.search}`;
if ("scrollRestoration" in history) history.scrollRestoration = "manual";
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[href^='/view']");
  if (a) {
    try { sessionStorage.setItem(SCROLL_KEY(), String(Math.round(window.scrollY))); } catch (_) { /* 저장 못 해도 동작에는 지장 없음 */ }
  }
});

async function fromUrl() {
  const p = new URLSearchParams(location.search);
  const q = p.get("q");
  if (p.get("mode")) modeSel.value = p.get("mode");
  if (!q) {
    showHome(true);
    q0.focus();
    return;
  }
  showHome(false);
  qInput.value = q;
  // 답변은 서버가 잠시 보관해 두므로 돌아왔을 때 다시 만들지 않고 바로 온다
  await Promise.all([runSearch(q, modeSel.value), runAnswer(q, modeSel.value)]);
  loadHistory();
  let y = null;
  try { y = sessionStorage.getItem(SCROLL_KEY()); sessionStorage.removeItem(SCROLL_KEY()); } catch (_) { /* 무시 */ }
  window.scrollTo(0, y !== null ? Number(y) : 0);
}

window.addEventListener("popstate", fromUrl);
initHeader().then((me) => {
  answerEnabled = Boolean(me.answer_model);
  answerModel.textContent = me.answer_model ? `모델 ${me.answer_model}` : "";
  document.getElementById("doc-count").textContent = `문서 ${me.documents.toLocaleString("ko-KR")}건`;
  document.getElementById("facts").textContent =
    `색인된 자료 ${me.documents.toLocaleString("ko-KR")}건${me.pack_title ? ` · ${me.pack_title}` : ""}`;
  const ex = document.getElementById("examples");
  for (const text of me.examples || []) {
    const b = el("button", "", text);
    b.type = "button";
    b.addEventListener("click", () => submitQuery(text));
    ex.append(b);
  }
  fromUrl();
});
