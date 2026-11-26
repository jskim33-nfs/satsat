"use strict";
const params = new URLSearchParams(location.search);
const docId = params.get("doc") || "";
let pageNo = parseInt(params.get("page") || "1", 10);
let zoom = 1.0;
const img = document.getElementById("page-img");

function applyZoom() {
  img.style.width = `${Math.round(zoom * 100)}%`;
  document.getElementById("zoom-label").textContent = `${Math.round(zoom * 100)}%`;
}

async function load(no) {
  let p;
  try {
    p = await api(`/api/page/${encodeURIComponent(docId)}/${no}`);
  } catch (e) {
    document.getElementById("doc-title").textContent = e.message;
    return;
  }
  pageNo = p.page_no;
  document.title = `샅샅 — ${p.title} ${p.page_no}쪽`;
  document.getElementById("doc-title").textContent = p.title;
  document.getElementById("page-label").textContent = `${p.page_no} / ${p.page_count}쪽`;
  img.src = p.image;
  document.getElementById("page-text").textContent = p.text || "(이 쪽에는 추출된 텍스트가 없습니다)";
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
  const notesBox = document.getElementById("notes-box");
  notesBox.hidden = !p.notes;
  document.getElementById("page-notes").textContent = p.notes;
  document.getElementById("prev").disabled = p.prev === null;
  document.getElementById("next").disabled = p.next === null;
  const u = new URLSearchParams(location.search);
  u.set("page", String(p.page_no));
  history.replaceState(null, "", `/view?${u}`);
}

document.getElementById("prev").addEventListener("click", () => load(pageNo - 1));
document.getElementById("next").addEventListener("click", () => load(pageNo + 1));
document.getElementById("zoom-in").addEventListener("click", () => { zoom = Math.min(3, zoom + 0.25); applyZoom(); });
document.getElementById("zoom-out").addEventListener("click", () => { zoom = Math.max(0.5, zoom - 0.25); applyZoom(); });
document.getElementById("back").addEventListener("click", () => {
  const back = params.get("back") || "";
  location.href = back.startsWith("?") ? `/${back}` : "/";
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "ArrowLeft" && pageNo > 1) load(pageNo - 1);
  if (ev.key === "ArrowRight") load(pageNo + 1);
});

applyZoom();
initHeader().then(() => load(pageNo));
