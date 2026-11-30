"use strict";
// 원본 확인 화면: 페이지 이미지(창에 맞춤·확대)·앞뒤 쪽·쪽 띠,
// 오른쪽에는 인용한 답변 문장·검색어와 맞는 부분·그림 설명·검색에 걸린 쪽·문서 정보.
// 서버 값은 textContent로만 넣는다.
const params = new URLSearchParams(location.search);
const docId = params.get("doc") || "";
const citeNo = params.get("n");
const backQs = params.get("back") || "";
const NEXT_DEPTH_KEY = "satsat-next-depth"; // 다음에 열릴 원본 화면의 걸음 수 (숫자만)
let depth = history.state && Number.isInteger(history.state.depth) ? history.state.depth : null;
if (depth === null) {
  try {
    depth = Number(sessionStorage.getItem(NEXT_DEPTH_KEY) || 0);
    sessionStorage.removeItem(NEXT_DEPTH_KEY);
  } catch (_) {
    depth = 0;
  }
  history.replaceState({ depth }, "");
}
const query = new URLSearchParams(backQs.startsWith("?") ? backQs.slice(1) : "").get("q") || "";
const hitPages = (params.get("hits") || "").replace(/[^\d,]/g, "");
let pageNo = parseInt(params.get("page") || "1", 10);
const citedPage = pageNo;
const FIT_MIN_WIDTH = 560; // 창에 맞춰도 이보다 작게 줄이지 않음 (글자가 읽히도록)
const ZOOM_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3];
let zoom = 1; // 창에 맞춘 크기에 대한 배율
let pageSize = null; // [폭, 높이] — 비율 계산용
const img = document.getElementById("page-img");
const scroller = document.querySelector(".page-scroll");

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// 창에 맞춘 폭: 쪽 전체가 보이게 (높이·폭 중 작은 쪽 기준), 단 하한은 FIT_MIN_WIDTH
function fitWidth() {
  const style = getComputedStyle(scroller);
  const padX = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
  const padY = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
  const w = scroller.clientWidth - padX;
  const h = scroller.clientHeight - padY;
  const ratio = pageSize ? pageSize[0] / pageSize[1] : 0.707;
  // 창이 낮으면 높이 기준으로 줄어들지만 하한 아래로는 안 감 (칸 자체가 더 좁으면 칸 폭)
  return Math.max(Math.min(w, h * ratio), Math.min(FIT_MIN_WIDTH, w));
}

// 휴대폰(한 칸 배치): 쪽 칸 높이 = 화면 높이 − 그 위 띠들 → 돌아가기 줄·쪽 이미지·쪽 띠가 한 화면에
function fitPaneToScreen() {
  const pane = document.querySelector(".page-pane");
  const top = pane.getBoundingClientRect().top + window.scrollY;
  document.documentElement.style.setProperty("--pane-top", `${Math.round(top)}px`);
}

function applyZoom() {
  fitPaneToScreen();
  img.style.width = `${Math.round(fitWidth() * zoom)}px`;
  document.getElementById("zoom-label").textContent = `${Math.round(zoom * 100)}%`;
}

function stepZoom(dir) {
  const i = ZOOM_STEPS.indexOf(zoom);
  zoom = ZOOM_STEPS[Math.min(ZOOM_STEPS.length - 1, Math.max(0, (i < 0 ? 2 : i) + dir))];
  applyZoom();
}

// 글 안의 검색어를 <mark>로 (DOM 노드로만 만든다)
function highlighted(text, terms) {
  const frag = document.createDocumentFragment();
  const low = text.toLowerCase();
  let i = 0;
  while (i < text.length) {
    let best = null;
    for (const t of terms) {
      const at = low.indexOf(t, i);
      if (at >= 0 && (best === null || at < best[0] || (at === best[0] && t.length > best[1]))) best = [at, t.length];
    }
    if (best === null) break;
    if (best[0] > i) frag.append(text.slice(i, best[0]));
    frag.append(el("mark", "", text.slice(best[0], best[0] + best[1])));
    i = best[0] + best[1];
  }
  if (i < text.length) frag.append(text.slice(i));
  return frag;
}

function viewHref(no) {
  const u = new URLSearchParams(location.search);
  u.set("page", String(no));
  return `/view?${u}`;
}

function thumbButton(it, current) {
  const b = el("button");
  b.type = "button";
  b.title = `${it.page_no}쪽`;
  b.setAttribute("aria-current", String(it.page_no === current));
  const t = el("img");
  t.src = it.thumb;
  t.alt = "";
  t.loading = "lazy";
  b.append(t);
  return b;
}

function renderStrip(items, current) {
  const strip = document.getElementById("strip");
  strip.replaceChildren();
  for (const it of items) {
    const b = thumbButton(it, current);
    b.addEventListener("click", () => load(it.page_no));
    strip.append(b);
  }
  // 현재 쪽을 띠 가운데로 — 띠만 옆으로 굴린다 (scrollIntoView는 화면 전체를 아래로 내려
  // 휴대폰에서 '결과로 돌아가기' 줄이 위로 가려졌다)
  const cur = strip.querySelector("[aria-current='true']");
  if (cur) strip.scrollLeft = cur.offsetLeft - (strip.clientWidth - cur.offsetWidth) / 2;
}

function renderSide(p) {
  // 답변에서 이 쪽을 인용한 문장
  const citedBox = document.getElementById("cited-box");
  const citedList = document.getElementById("cited-list");
  const citedNote = document.getElementById("cited-note");
  citedList.replaceChildren();
  for (const s of p.cited || []) {
    const li = el("li", s.kind === "quote" ? "quote" : "summary");
    li.append(el("span", "kind", s.kind === "quote" ? "원문 인용" : "AI 요약"), el("span", "", s.text));
    for (const n of s.n) li.append(el("span", "cite", String(n)));
    citedList.append(li);
  }
  const fromCite = citeNo && p.page_no === citedPage;
  citedBox.hidden = !(p.cited && p.cited.length) && !fromCite;
  citedNote.textContent = p.cited && p.cited.length
    ? "문장과 왼쪽 이미지를 대조해 보세요."
    : fromCite ? `답변의 근거 [${citeNo}]로 쓰인 쪽입니다. (답변 보관 시간이 지나 문장은 표시하지 못합니다)` : "";

  // 검색어와 맞는 부분
  const matchList = document.getElementById("match-list");
  matchList.replaceChildren();
  for (const m of p.matches || []) {
    const li = el("li");
    li.append(highlighted(m.text, m.terms));
    matchList.append(li);
  }
  document.getElementById("match-box").hidden = !(p.matches && p.matches.length);

  // 그림 설명(AI)
  document.getElementById("fig-box").hidden = !p.figure;
  document.getElementById("fig-text").textContent = p.figure || "";

  // OCR(AI 판독)
  const ocrBox = document.getElementById("ocr-box");
  ocrBox.hidden = !p.ocr;
  if (p.ocr) {
    document.getElementById("ocr-text").textContent = p.ocr.text || "(읽힌 글자가 없습니다)";
    const agree = document.getElementById("ocr-agree");
    agree.textContent = p.ocr.agreement === null
      ? "교차 확인 없음"
      : `교차 확인 일치도 ${Math.round(p.ocr.agreement * 100)}%${p.ocr.low_agreement ? " — 낮음, 이미지로 확인 필요" : ""}`;
    agree.classList.toggle("warn", !!p.ocr.low_agreement);
  }

  // 이 문서에서 검색에 걸린 쪽
  const hits = document.getElementById("hit-pages");
  hits.replaceChildren();
  for (const it of p.hit_pages || []) {
    const b = thumbButton(it, p.page_no);
    b.append(el("span", "", `${it.page_no}쪽`));
    b.addEventListener("click", () => load(it.page_no));
    hits.append(b);
  }
  document.getElementById("hits-box").hidden = (p.hit_pages || []).length < 2;

  // 발표자 노트
  document.getElementById("notes-box").hidden = !p.notes;
  document.getElementById("page-notes").textContent = p.notes;

  // 문서 정보
  const d = p.doc || {};
  document.getElementById("doc-name").textContent = d.name || "-";
  document.getElementById("doc-fmt").textContent = d.fmt || "-";
  document.getElementById("doc-pages").textContent = `${p.page_count}쪽`;
  const vars = document.getElementById("variants");
  vars.replaceChildren();
  for (const v of d.variants || []) {
    const li = el("li");
    const a = el("a", "", v.title || "(제목 없음)");
    const u = new URLSearchParams({ doc: v.doc_id, page: "1", back: backQs });
    a.href = `/view?${u}`;
    a.addEventListener("click", () => setNextDepth(depth > 0 ? depth + 1 : 0));
    li.append(a);
    if (v.fmt) li.append(el("span", "fmt", v.fmt));
    vars.append(li);
  }
  document.getElementById("variants-box").hidden = !(d.variants && d.variants.length);

  // 뽑은 글 전체 (접어 둠)
  document.getElementById("page-text").textContent = p.text || "(이 쪽에는 뽑힌 글이 없습니다)";
}

async function load(no) {
  let p;
  const qs = new URLSearchParams();
  if (query) qs.set("q", query);
  if (hitPages) qs.set("hits", hitPages);
  try {
    p = await api(`/api/page/${encodeURIComponent(docId)}/${no}${qs.toString() ? `?${qs}` : ""}`);
  } catch (e) {
    document.getElementById("doc-title").textContent = e.message;
    return;
  }
  pageNo = p.page_no;
  document.title = `샅샅 — ${p.title} ${p.page_no}쪽`;
  document.getElementById("doc-title").textContent = p.title;
  document.getElementById("page-label").textContent = `${p.page_no} / ${p.page_count}쪽`;
  pageSize = p.width && p.height ? [p.width, p.height] : null;
  applyZoom();
  img.src = p.image;
  scroller.scrollTo(0, 0);
  renderSide(p);
  document.getElementById("prev").disabled = p.prev === null;
  document.getElementById("next").disabled = p.next === null;
  renderStrip(p.strip || [], p.page_no);
  history.replaceState(history.state, "", viewHref(p.page_no)); // 걸음 수(depth)는 그대로
}

document.getElementById("prev").addEventListener("click", () => load(pageNo - 1));
document.getElementById("next").addEventListener("click", () => load(pageNo + 1));
document.getElementById("zoom-in").addEventListener("click", () => stepZoom(1));
document.getElementById("zoom-out").addEventListener("click", () => stepZoom(-1));
document.getElementById("zoom-fit").addEventListener("click", () => { zoom = 1; applyZoom(); });
window.addEventListener("resize", applyZoom);
// 결과 화면에서 왔으면 브라우저 '뒤로'로 돌아간다 → 메모리에 둔 결과 화면을 그대로(다시 찾지 않음).
// 이 원본 화면이 결과 화면에서 몇 걸음째인지(depth)는 이 화면의 history 항목에 적어 둔다 —
// 브라우저 뒤로·앞으로를 오가도 항목마다 제 값. 주소를 직접 열었으면 0 → 결과 화면을 새로 연다
function setNextDepth(n) {
  try { sessionStorage.setItem(NEXT_DEPTH_KEY, String(n)); } catch (_) { /* 무시 */ }
}
document.getElementById("back").addEventListener("click", () => {
  if (depth > 0 && history.length > depth) {
    history.go(-depth);
    return;
  }
  location.href = backQs.startsWith("?") ? `/${backQs}` : "/";
});
document.addEventListener("keydown", (ev) => {
  if (ev.target.closest("input, select, textarea")) return;
  if (ev.key === "ArrowLeft" && pageNo > 1) load(pageNo - 1);
  if (ev.key === "ArrowRight") load(pageNo + 1);
});

initHeader().then(() => load(pageNo));
