"use strict";
const form = document.getElementById("search-form");
const qInput = document.getElementById("q");
const modeSel = document.getElementById("mode");
const list = document.getElementById("results");
const summary = document.getElementById("summary");
const tpl = document.getElementById("hit-tpl");

const answerBox = document.getElementById("answer");
const answerStatus = document.getElementById("answer-status");
const answerBody = document.getElementById("answer-body");
const answerCites = document.getElementById("answer-cites");
const answerModel = document.getElementById("answer-model");
let answerEnabled = false;
let answerSeq = 0; // 새 검색을 하면 늦게 온 이전 답변은 버린다

function viewUrl(hit) {
  const back = encodeURIComponent(location.search);
  return `/view?doc=${hit.doc_id}&page=${hit.page_no}&back=${back}`;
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
  const terms = data.expanded_terms.length ? ` · 용어 사전: ${data.expanded_terms.join(", ")}` : "";
  summary.textContent = data.hits.length
    ? `결과 ${data.hits.length}쪽${terms}`
    : `자료에서 찾지 못했습니다${terms}`;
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
    node.querySelector(".hit-meta").textContent = `${h.page_no}쪽 · 순위 ${h.rank}`;
    node.querySelector(".snippet").textContent = h.snippet;
    node.querySelector(".ocr-badge").hidden = h.snippet_source !== "ocr";
    list.appendChild(node);
  }
}

function citeLink(e) {
  const a = document.createElement("a");
  a.className = "cite";
  a.href = viewUrl(e);
  a.textContent = `[${e.n}]`;
  a.title = `${e.title} · ${e.page_no}쪽`;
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
    const li = document.createElement("li");
    li.className = s.kind === "quote" ? "sent quote" : "sent summary";
    const tag = document.createElement("span");
    tag.className = "kind";
    tag.textContent = s.kind === "quote" ? "원문 인용" : "AI 요약";
    const text = document.createElement("span");
    text.className = "sent-text";
    text.textContent = s.text;
    li.append(tag, text);
    for (const n of s.evidence) if (byN.has(n)) li.append(" ", citeLink(byN.get(n)));
    answerBody.appendChild(li);
  }
  for (const e of data.evidence) {
    const row = document.createElement("a");
    row.className = "cite-row";
    row.href = viewUrl(e);
    if (e.thumb) {
      const img = document.createElement("img");
      img.src = e.thumb;
      img.alt = "";
      img.loading = "lazy";
      row.appendChild(img);
    }
    const label = document.createElement("span");
    label.textContent = `[${e.n}] ${e.title || "(제목 없음)"} · ${e.page_no}쪽`;
    row.appendChild(label);
    answerCites.appendChild(row);
  }
}

form.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const q = qInput.value.trim();
  if (!q) return;
  const params = new URLSearchParams({ q, mode: modeSel.value });
  history.pushState(null, "", `/?${params}`);
  runSearch(q, modeSel.value);
  runAnswer(q, modeSel.value);
});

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
    answerBox.hidden = true;
    return;
  }
  qInput.value = q;
  // 답변은 서버가 잠시 보관해 두므로 돌아왔을 때 다시 만들지 않고 바로 온다
  await Promise.all([runSearch(q, modeSel.value), runAnswer(q, modeSel.value)]);
  let y = null;
  try { y = sessionStorage.getItem(SCROLL_KEY()); sessionStorage.removeItem(SCROLL_KEY()); } catch (_) { /* 무시 */ }
  if (y !== null) window.scrollTo(0, Number(y));
}

window.addEventListener("popstate", fromUrl);
initHeader().then((me) => {
  answerEnabled = Boolean(me.answer_model);
  answerModel.textContent = me.answer_model ? `모델: ${me.answer_model}` : "";
  fromUrl();
});
