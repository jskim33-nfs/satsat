"use strict";
const form = document.getElementById("search-form");
const qInput = document.getElementById("q");
const modeSel = document.getElementById("mode");
const list = document.getElementById("results");
const summary = document.getElementById("summary");
const tpl = document.getElementById("hit-tpl");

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

form.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const q = qInput.value.trim();
  if (!q) return;
  const params = new URLSearchParams({ q, mode: modeSel.value });
  history.pushState(null, "", `/?${params}`);
  runSearch(q, modeSel.value);
});

function fromUrl() {
  const p = new URLSearchParams(location.search);
  const q = p.get("q");
  if (p.get("mode")) modeSel.value = p.get("mode");
  if (q) {
    qInput.value = q;
    runSearch(q, modeSel.value);
  }
}

window.addEventListener("popstate", fromUrl);
initHeader().then(fromUrl);
