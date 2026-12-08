"use strict";
// 검색 화면 (D-24 ② 검색엔진형): 처음엔 가운데 검색창, 검색하면 답변 → 문서별 결과 + 최근 검색.
// XSS 방지: 서버 값은 textContent로만 넣는다 (HTML 문자열로 넣지 않음).
const MODE = "hybrid"; // 키워드 + 의미 고정 (설정 화면이 생기면 거기서 바꾼다)
const RESULT_PAGES = 40; // 문서로 묶기 전 쪽 결과 수
const form = document.getElementById("search-form");
const qInput = document.getElementById("q");
const landingForm = document.getElementById("landing-form");
const q0 = document.getElementById("q0");
const landing = document.getElementById("landing");
const resultsPage = document.getElementById("results-page");
const list = document.getElementById("results");
const summary = document.getElementById("summary");
const tpl = document.getElementById("doc-tpl");
const answerBox = document.getElementById("answer");
const answerStatus = document.getElementById("answer-status");
const answerBody = document.getElementById("answer-body");
const answerLoading = document.getElementById("answer-loading");
const answerLoadingMsg = document.getElementById("answer-loading-msg");

// 기다리는 동안 번갈아 보이는 말 (마지막 것은 실제로 하는 일: 문장마다 근거 번호·인용 확인)
const LOADING_MSGS = [
  "근거 자료를 샅샅이 읽는 중…",
  "AI가 열심히 정리 중입니다!",
  "중요한 문장에 형광펜 긋는 중…",
  "근거 번호를 하나하나 맞춰 보는 중…",
];
let loadingTimer = null;
function showLoading(on) {
  clearInterval(loadingTimer);
  answerLoading.hidden = !on;
  if (!on) return;
  let i = 0;
  answerLoadingMsg.textContent = LOADING_MSGS[0];
  loadingTimer = setInterval(() => {
    i = (i + 1) % LOADING_MSGS.length;
    answerLoadingMsg.textContent = LOADING_MSGS[i];
  }, 2500);
}
const answerCites = document.getElementById("answer-cites");
const answerFigure = document.getElementById("answer-figure");
const historyList = document.getElementById("history");
const externalBox = document.getElementById("external");
let answerEnabled = false;
let answerSeq = 0; // 새 검색을 하면 늦게 온 이전 답변은 버린다

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// pages: 이 문서에서 검색에 걸린 쪽들 → 원본 화면 오른쪽에 썸네일로
function viewUrl(hit, n, pages) {
  const back = encodeURIComponent(location.search);
  const cite = n ? `&n=${n}` : "";
  const hits = pages && pages.length > 1 ? `&hits=${pages.map((h) => h.page_no).join(",")}` : "";
  return `/view?doc=${hit.doc_id}&page=${hit.page_no}${cite}${hits}&back=${back}`;
}

function showHome(home) {
  document.body.classList.toggle("home", home);
  landing.hidden = !home;
  resultsPage.hidden = home;
}

// 쪽 결과 → 문서 카드. 같은 내용의 여러 판(유사 중복 묶음)은 한 카드로 접는다.
// 대표 = 그 묶음에서 가장 잘 맞은 문서, 카드의 쪽 띠는 대표 문서의 쪽만.
function groupByDoc(hits, groups) {
  const cards = new Map();
  for (const h of hits) {
    const key = h.group || h.doc_id;
    if (!cards.has(key)) cards.set(key, { doc_id: h.doc_id, title: h.title, pages: [], firstHit: new Map() });
    const c = cards.get(key);
    if (h.doc_id === c.doc_id) c.pages.push(h);
    if (!c.firstHit.has(h.doc_id)) c.firstHit.set(h.doc_id, h);
  }
  for (const [key, c] of cards) {
    c.variants = (groups[key] || []).filter((m) => m.doc_id !== c.doc_id);
  }
  return [...cards.values()];
}

function renderDoc(d, target = list) {
  const node = tpl.content.cloneNode(true);
  const li = node.querySelector(".doc");
  const thumbLink = node.querySelector(".doc-thumb");
  const thumb = thumbLink.querySelector("img");
  const title = node.querySelector(".doc-title");
  const pg = node.querySelector(".pg");
  const snippet = node.querySelector(".snippet");
  const ocr = node.querySelector(".ocr-badge");
  const strip = node.querySelector(".pages");
  title.textContent = d.title || "(제목 없음)";
  node.querySelector(".pages-n").textContent = d.pages.length > 1 ? `맞은 쪽 ${d.pages.length}개` : "";

  function select(h) {
    const url = viewUrl(h, undefined, d.pages);
    thumbLink.href = url;
    title.href = url;
    if (h.thumb) { thumb.src = h.thumb; thumb.hidden = false; } else thumb.hidden = true;
    pg.textContent = `${h.page_no}쪽`;
    snippet.textContent = h.snippet;
    ocr.hidden = h.snippet_source === "text";
    ocr.textContent = h.snippet_source === "figure" ? "그림 설명(AI)" : "OCR(AI 판독)";
    ocr.title = h.snippet_source === "figure"
      ? "원문이 아니라 AI가 쪽 안의 그림을 보고 쓴 설명입니다"
      : "원문이 아니라 AI가 페이지 이미지에서 읽은 글자입니다";
    for (const b of strip.children) b.setAttribute("aria-pressed", String(b.dataset.page === String(h.page_no)));
  }

  if (d.variants.length) {
    const det = node.querySelector(".variants");
    det.hidden = false;
    const formats = [...new Set(d.variants.map((v) => v.fmt).filter(Boolean))].join("·");
    det.querySelector("summary").textContent = `같은 내용의 다른 판 ${d.variants.length}건${formats ? ` (${formats})` : ""}`;
    const ul = det.querySelector("ul");
    for (const v of d.variants) {
      const hit = d.firstHit.get(v.doc_id) || { doc_id: v.doc_id, page_no: 1 };
      const a = el("a", "", v.title || "(제목 없음)");
      a.href = viewUrl(hit);
      const li = el("li");
      li.append(a);
      if (v.fmt) li.append(el("span", "fmt", v.fmt));
      ul.append(li);
    }
  }

  if (d.pages.length > 1) {
    for (const h of d.pages) {
      const b = el("button", "page-chip");
      b.type = "button";
      b.dataset.page = String(h.page_no);
      b.title = `${h.page_no}쪽 미리보기`;
      if (h.thumb) {
        const im = el("img");
        im.src = h.thumb;
        im.alt = "";
        im.loading = "lazy";
        b.append(im);
      }
      b.append(el("span", "", `${h.page_no}쪽`));
      b.addEventListener("click", () => select(h));
      strip.append(b);
    }
  } else {
    strip.remove();
  }
  select(d.pages[0]);
  target.appendChild(li);
}

// 재정렬 점수가 낮은 문서(대표 쪽 기준)는 맨 아래 접힌 묶음으로 (D-35). 지우지 않고 펼쳐 볼 수 있다.
// 구어체 질문은 점수가 다 낮게 나와 전부 접히기도 한다 → 위에서 MIN_SHOWN건은 항상 보인다
const MIN_SHOWN = 3;
function renderDocs(docs) {
  const shown = (d, i) => i < MIN_SHOWN || !d.pages[0].low;
  const main = docs.filter(shown);
  const low = docs.filter((d, i) => !shown(d, i));
  main.forEach((d) => renderDoc(d));
  if (!low.length) return;
  const wrap = el("li", "low-group");
  const det = el("details");
  const sum = el("summary", "", `관련이 낮을 수 있는 결과 ${low.length}건`);
  sum.title = "재정렬 모델이 질문과 관련이 낮다고 본 결과입니다. 눌러서 펼칠 수 있습니다";
  const inner = el("ol", "docs low-results");
  det.append(sum, inner);
  wrap.append(det);
  list.appendChild(wrap);
  low.forEach((d) => renderDoc(d, inner));
}

// 처음이거나 한동안 안 쓰면 AI 모델을 메모리에 올리느라 느리다 (D-36) — 오래 걸릴 때만 안내
const SLOW_HINT = "처음 검색하거나 한동안 쓰지 않은 뒤에는 AI 모델을 불러오느라 10~20초쯤 걸릴 수 있습니다.";

// 외부 자료 패널 (예: 리콜) — 내부 문서 결과와 섞지 않는다. 서버가 로컬 DB에서만 맞춘 결과 (D-06)
function fmtTime(sec) {
  if (!sec) return "-";
  const d = new Date(sec * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

// 값 속 http(s) 주소만 새 창 링크로 (HTML로 넣지 않고 글자·링크 노드로 만든다)
const URL_RE = /https?:\/\/[^\s<>"'()]+[^\s<>"'().,;:]/g;
function linkified(tag, text) {
  const node = el(tag);
  let last = 0;
  for (const m of text.matchAll(URL_RE)) {
    node.append(text.slice(last, m.index));
    const a = el("a", "", m[0]);
    a.href = m[0];
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    node.append(a);
    last = m.index + m[0].length;
  }
  node.append(text.slice(last));
  return node;
}

function renderExternal(panels) {
  externalBox.replaceChildren();
  externalBox.hidden = !panels || !panels.length;
  if (externalBox.hidden) return;
  for (const p of panels) {
    const sec = el("section", "panel ext");
    const head = el("header", "panel-head");
    head.append(el("h2", "", p.label || p.name), el("span", "ext-n", `관련 ${p.total}건`));
    const ul = el("ul", "ext-list");
    for (const it of p.items) {
      const li = el("li", "ext-item");
      const det = el("details");
      const sum = el("summary");
      const fields = new Map(it.fields);
      const sub = [fields.get("브랜드"), fields.get("모델")].filter(Boolean).join(" · ") || (it.fields[0] || [])[1] || "";
      sum.append(el("span", "ext-title", it.title));
      if (sub) sum.append(el("span", "ext-sub", sub));
      if (it.published) sum.append(el("span", "ext-date", `공표 ${it.published}`));
      const dl = el("dl", "ext-fields");
      for (const [k, v] of it.fields) dl.append(el("dt", "", k), linkified("dd", v));
      det.append(sum, dl);
      if (it.url) {
        const a = el("a", "ext-link", "원문 보기 (제공 기관 누리집)");
        a.href = it.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        det.append(a);
      }
      li.append(det);
      ul.append(li);
    }
    sec.append(head, ul);
    const foot = el("div", "ext-foot");
    if (p.total > p.items.length) {
      foot.append(el("p", "", `그 밖에 ${p.total - p.items.length}건 더 있습니다. 브랜드·모델명을 넣으면 좁혀집니다.`));
    }
    foot.append(el("p", "", `출처: ${p.agency} · 동기화 ${fmtTime(p.synced_at)}`));
    if (p.notice) foot.append(el("p", "", p.notice));
    sec.append(foot);
    externalBox.append(sec);
  }
}

async function runSearch(q) {
  summary.textContent = "찾는 중…";
  list.replaceChildren();
  renderExternal([]);
  const slow = setTimeout(() => { summary.textContent = `찾는 중… ${SLOW_HINT}`; }, 3000);
  let data;
  try {
    data = await api(`/api/search?q=${encodeURIComponent(q)}&mode=${MODE}&k=${RESULT_PAGES}`);
  } catch (e) {
    summary.textContent = e.message;
    return;
  } finally {
    clearTimeout(slow);
  }
  const docs = groupByDoc(data.hits, data.groups || {});
  const parts = [];
  parts.push(data.hits.length ? `문서 ${docs.length}건 · 쪽 ${data.hits.length}개` : "자료에서 찾지 못했습니다");
  if (data.expanded_terms.length) parts.push(`용어 사전으로 넓힘: ${data.expanded_terms.join(", ")}`);
  if ((data.variant_terms || []).length) parts.push(`다른 표기도 찾음: ${data.variant_terms.join(", ")}`);
  summary.textContent = parts.join(" · ");
  renderDocs(docs);
  renderExternal(data.external);
}

function citeLink(e) {
  const a = el("a", "cite", String(e.n));
  a.href = viewUrl(e, e.n);
  a.title = `근거 ${e.n}: ${e.title} · ${e.page_no}쪽`;
  return a;
}

function renderSentence(s, byN) {
  const li = el("li", s.kind === "quote" ? "sent quote" : "sent summary");
  li.append(el("span", "kind", s.kind === "quote" ? "원문 인용" : "AI 요약"), el("span", "sent-text", s.text));
  for (const n of s.evidence) if (byN.has(n)) li.append(citeLink(byN.get(n)));
  answerBody.appendChild(li);
}

// 최종 답 (검증을 다시 한 결과) — 흘려 받은 문장들을 이것으로 바꿔 그린다
function renderAnswer(data) {
  showLoading(false);
  answerBody.replaceChildren();
  answerCites.replaceChildren();
  if (!data.found) {
    answerStatus.textContent = data.error
      ? `답변을 만들지 못했습니다 (${data.error}). 아래 검색 결과를 직접 확인하세요.`
      : `${data.not_found_text} — 검색된 근거로는 이 질문에 답할 수 없습니다. 아래 결과를 직접 확인하세요.`;
    return;
  }
  answerStatus.textContent = data.cached ? "" : `${data.seconds}초`;
  const byN = new Map(data.evidence.map((e) => [e.n, e]));
  for (const s of data.sentences) renderSentence(s, byN);
  for (const e of data.evidence) {
    const row = el("a", "cite-row");
    row.href = viewUrl(e, e.n);
    row.append(el("b", "", String(e.n)), el("span", "", `${e.title || "(제목 없음)"} · ${e.page_no}쪽`));
    answerCites.appendChild(row);
  }
  // 대표 근거 페이지: 가장 많은 문장이 인용한 쪽을 크게
  const lead = byN.get(data.lead);
  if (lead && lead.thumb) {
    answerFigure.href = viewUrl(lead, lead.n);
    answerFigure.querySelector("img").src = lead.thumb;
    answerFigure.querySelector(".cap").textContent = `근거 ${lead.n} · ${lead.page_no}쪽`;
    answerFigure.title = `${lead.title} · ${lead.page_no}쪽 열기`;
    answerFigure.hidden = false;
  }
}

// 답변을 만들어지는 대로: 서버가 검증을 마친 문장을 한 줄씩 보내고, 끝에 최종 답을 보낸다
async function runAnswer(q) {
  if (!answerEnabled) return;
  const seq = ++answerSeq;
  answerBox.hidden = false;
  answerBody.replaceChildren();
  answerCites.replaceChildren();
  answerFigure.hidden = true;
  answerStatus.textContent = "";
  showLoading(true);
  let started = false;
  const slow = setTimeout(() => {
    if (!started && seq === answerSeq) answerStatus.textContent = SLOW_HINT;
  }, 5000);
  const liveCites = new Map();
  try {
    const res = await fetch("/api/answer/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Satsat": "1" },
      body: JSON.stringify({ q, mode: MODE }),
    });
    if (res.status === 401) {
      location.href = "/login";
      return;
    }
    if (!res.ok || !res.body) {
      const body = await res.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : "요청 실패");
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (seq !== answerSeq) {
        reader.cancel();
        return;
      }
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const lineText = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!lineText) continue;
        const msg = JSON.parse(lineText);
        if (msg.type === "sentence") {
          if (!started) {
            started = true;
            showLoading(false);
            answerStatus.textContent = "답변을 쓰는 중…";
          }
          for (const c of msg.cites) liveCites.set(c.n, c);
          renderSentence(msg, liveCites);
        } else if (msg.type === "done") {
          renderAnswer(msg);
        }
      }
    }
  } catch (e) {
    if (seq === answerSeq) {
      showLoading(false);
      answerStatus.textContent = `답변 실패: ${e.message}`;
    }
  } finally {
    clearTimeout(slow);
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
  const current = new URLSearchParams(location.search).get("q");
  for (const it of data.items) {
    const a = el("a", "", it.q);
    a.href = `/?${new URLSearchParams({ q: it.q })}`;
    a.title = it.q;
    if (it.q === current) a.setAttribute("aria-current", "true");
    const li = el("li");
    li.append(a);
    historyList.append(li);
  }
}

function submitQuery(q, fromPhoto = false) {
  q = q.trim();
  if (!q) return;
  history.pushState(null, "", `/?${new URLSearchParams(fromPhoto ? { q, from: "photo" } : { q })}`);
  fromUrl();
}

form.addEventListener("submit", (ev) => { ev.preventDefault(); submitQuery(qInput.value); });
landingForm.addEventListener("submit", (ev) => { ev.preventDefault(); submitQuery(q0.value); });
// 휴대폰: 첫 화면 검색칸을 누르면 화면을 위로 붙인다(키보드에 가리지 않게). 예시 단추를 누를 틈을 두고 해제
// (처음 화면의 자동 포커스로는 키보드가 안 뜨므로, 손가락으로 누를 때만)
q0.addEventListener("pointerdown", (ev) => {
  if (ev.pointerType === "mouse") return;
  document.body.classList.add("typing");
  window.scrollTo(0, 0);
});
q0.addEventListener("blur", () => setTimeout(() => document.body.classList.remove("typing"), 200));

// 원본 화면에서 돌아오면 보던 위치로 (스크롤 위치 숫자만 이 탭의 sessionStorage에)
const NEXT_DEPTH_KEY = "satsat-next-depth"; // 원본 화면이 결과 화면에서 몇 걸음째인지 (숫자만)
const SCROLL_KEY = () => `satsat-scroll:${location.search}`;
if ("scrollRestoration" in history) history.scrollRestoration = "manual";
document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[href^='/view']");
  if (a) {
    try {
      sessionStorage.setItem(SCROLL_KEY(), String(Math.round(window.scrollY)));
      sessionStorage.setItem(NEXT_DEPTH_KEY, "1"); // 원본 화면의 '결과로 돌아가기'가 브라우저 뒤로 가기로
    } catch (_) { /* 저장 못 해도 동작에는 지장 없음 */ }
  }
});
// 뒤로 가기로 돌아오면 브라우저가 메모리에 둔 이 화면을 그대로 보인다(다시 찾지 않음).
// 그사이 로그아웃·세션 만료였으면 확인해서 로그인 화면으로
window.addEventListener("pageshow", (ev) => {
  if (ev.persisted) api("/api/me").catch(() => {});
});

async function fromUrl() {
  const q = new URLSearchParams(location.search).get("q");
  if (!q) {
    showHome(true);
    q0.focus();
    return;
  }
  showHome(false);
  qInput.value = q;
  document.getElementById("photo-note").hidden = new URLSearchParams(location.search).get("from") !== "photo";
  // 검색 결과·답변은 서버가 잠시 보관해 두므로 돌아왔을 때 다시 찾거나 만들지 않고 바로 온다
  await Promise.all([runSearch(q), runAnswer(q)]);
  loadHistory();
  let y = null;
  try { y = sessionStorage.getItem(SCROLL_KEY()); sessionStorage.removeItem(SCROLL_KEY()); } catch (_) { /* 무시 */ }
  window.scrollTo(0, y !== null ? Number(y) : 0);
}

window.addEventListener("popstate", fromUrl);
initHeader().then((me) => {
  answerEnabled = Boolean(me.answer_model);
  setupVoice(Boolean(me.voice));
  setupPhoto(Boolean(me.photo));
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

// ───────── 말로 검색 (D-39) ─────────
// 녹음 → 이 PC의 서버가 글로 바꿈(음성은 외부로 안 나감) → 바로 검색.
// 말이 끝나고 잠깐 조용하면 저절로 멈춘다. 한 번 더 누르면 바로 멈춘다.
const VOICE = {
  silenceMs: 1100, // 말이 끝난 뒤 이만큼 조용하면 멈춤
  maxMs: 12000, // 최대 녹음 길이
  noSpeechMs: 6000, // 이때까지 말이 없으면 그만
};
let voiceRec = null;

function pickMime() {
  for (const m of ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"]) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}

function voiceState(btn, input, state, note) {
  btn.classList.toggle("rec", state === "rec");
  btn.classList.toggle("busy", state === "busy");
  btn.setAttribute("aria-pressed", state === "rec" ? "true" : "false");
  input.placeholder = note || "무엇을 찾을까요?";
}

async function startVoice(btn, input) {
  if (voiceRec) {
    voiceRec.stop(); // 한 번 더 누르면 바로 멈춤
    return;
  }
  if (btn.classList.contains("busy")) return;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (e) {
    voiceState(btn, input, "", e && e.name === "NotAllowedError" ? "마이크 사용을 허용해 주세요" : "마이크를 쓸 수 없습니다");
    return;
  }
  const mime = pickMime();
  const rec = new MediaRecorder(stream, mime ? { mimeType: mime, audioBitsPerSecond: 32000 } : undefined);
  const chunks = [];
  rec.ondataavailable = (ev) => { if (ev.data.size) chunks.push(ev.data); };

  // 말소리 감지: 처음 0.3초로 주변 소음 크기를 재고, 그보다 확실히 크면 '말하는 중'
  const ac = new (window.AudioContext || window.webkitAudioContext)();
  const an = ac.createAnalyser();
  an.fftSize = 1024;
  ac.createMediaStreamSource(stream).connect(an);
  const buf = new Float32Array(an.fftSize);
  const t0 = performance.now();
  let floor = 0.004, floorN = 0, spoke = false, lastLoud = t0, heard = false;
  const tick = setInterval(() => {
    an.getFloatTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += v * v;
    const rms = Math.sqrt(sum / buf.length);
    const now = performance.now();
    if (now - t0 < 300) {
      floor = (floor * floorN + rms) / ++floorN;
      return;
    }
    if (rms > Math.max(0.015, floor * 3)) {
      spoke = true;
      heard = true;
      lastLoud = now;
    }
    if ((spoke && now - lastLoud > VOICE.silenceMs) || now - t0 > VOICE.maxMs || (!spoke && now - t0 > VOICE.noSpeechMs)) {
      rec.stop();
    }
  }, 100);

  rec.onstop = async () => {
    clearInterval(tick);
    stream.getTracks().forEach((t) => t.stop());
    ac.close();
    voiceRec = null;
    if (!heard) {
      voiceState(btn, input, "", "말씀을 듣지 못했어요. 마이크를 다시 눌러 주세요");
      return;
    }
    voiceState(btn, input, "busy", "알아듣는 중…");
    const blob = new Blob(chunks, { type: rec.mimeType || mime || "audio/webm" });
    try {
      const res = await fetch("/api/transcribe", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": blob.type, "X-Satsat": "1" },
        body: blob,
      });
      if (res.status === 401) {
        location.href = "/login";
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "음성 인식 실패");
      const text = (data.text || "").trim();
      voiceState(btn, input, "");
      if (!text) {
        input.placeholder = "잘 알아듣지 못했어요. 다시 말씀해 주세요";
        return;
      }
      input.value = text;
      submitQuery(text); // 인식이 끝나면 바로 검색 (사용자 결정 2026-11-30)
    } catch (e) {
      voiceState(btn, input, "", e.message);
    }
  };
  voiceRec = rec;
  input.value = "";
  voiceState(btn, input, "rec", "듣는 중… 말이 끝나면 바로 찾아요");
  rec.start();
}

function setupVoice(enabled) {
  const ok = enabled && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder && window.isSecureContext;
  for (const [f, input] of [[form, qInput], [landingForm, q0]]) {
    const btn = f.querySelector(".mic");
    if (!btn) continue;
    btn.hidden = !ok;
    btn.parentElement.classList.toggle("has-mic", Boolean(ok)); // 입력 글이 마이크 밑으로 들어가지 않게
    if (ok) btn.addEventListener("click", () => startVoice(btn, input));
  }
}

// ───────── 사진으로 검색 (D-44) ─────────
// 사진 → 이 PC의 AI가 검색어 한 줄로(사진은 외부로 안 나가고 저장하지 않음) → 그 검색어로 바로 검색.
// 📷 단추(휴대폰은 카메라), 검색칸에 붙여 넣기(Ctrl+V), 끌어다 놓기.
const PHOTO_EDGE = 1600; // 보내기 전에 긴 변을 이만큼으로 줄임 (서버도 같은 크기로 줄인다)

async function shrinkPhoto(file) {
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    const s = Math.min(1, PHOTO_EDGE / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * s);
    c.height = Math.round(bmp.height * s);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    bmp.close();
    const blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.9));
    return blob || file;
  } catch (_) {
    return file; // 못 줄이면 원본 그대로 (서버가 줄인다)
  }
}

let photoBusy = false;

async function photoSearch(file, btn, input) {
  if (!file || !(file.type || "").startsWith("image/") || photoBusy) return;
  photoBusy = true;
  btn.classList.add("busy");
  input.value = "";
  input.placeholder = "사진을 읽는 중… (10초 안팎)";
  try {
    const body = await shrinkPhoto(file);
    const res = await fetch("/api/photo-query", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": body.type || "image/jpeg", "X-Satsat": "1" },
      body,
    });
    if (res.status === 401) {
      location.href = "/login";
      return;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "사진을 읽지 못했습니다");
    input.placeholder = "무엇을 찾을까요?";
    input.value = data.query;
    submitQuery(data.query, true);
  } catch (e) {
    input.placeholder = e.message;
  } finally {
    photoBusy = false;
    btn.classList.remove("busy");
  }
}

function imageFrom(list) {
  for (const f of list || []) if ((f.type || "").startsWith("image/")) return f;
  return null;
}

function setupPhoto(enabled) {
  const picker = document.createElement("input");
  picker.type = "file";
  picker.accept = "image/*";
  let target = null;
  picker.addEventListener("change", () => {
    const f = picker.files && picker.files[0];
    picker.value = "";
    if (f && target) photoSearch(f, target[0], target[1]);
  });
  for (const [f, input] of [[form, qInput], [landingForm, q0]]) {
    const btn = f.querySelector(".cam");
    if (!btn) continue;
    btn.hidden = !enabled;
    const field = btn.parentElement;
    field.classList.toggle("has-cam", enabled);
    if (!enabled) continue;
    btn.addEventListener("click", () => { target = [btn, input]; picker.click(); });
    input.addEventListener("paste", (ev) => {
      const img = imageFrom(ev.clipboardData && ev.clipboardData.files);
      if (img) { ev.preventDefault(); photoSearch(img, btn, input); }
    });
    field.addEventListener("dragover", (ev) => {
      if (ev.dataTransfer && [...ev.dataTransfer.types].includes("Files")) { ev.preventDefault(); field.classList.add("drop"); }
    });
    field.addEventListener("dragleave", () => field.classList.remove("drop"));
    field.addEventListener("drop", (ev) => {
      field.classList.remove("drop");
      const img = imageFrom(ev.dataTransfer && ev.dataTransfer.files);
      if (img) { ev.preventDefault(); photoSearch(img, btn, input); }
    });
  }
}
