"use strict";
// 목업 더미 데이터 — 전부 가상 문서·가상 수치. 실제 기관 자료 아님.
const MOCK = {
  query: "리튬이온배터리 열폭주 때 나오는 가스를 정리한 자료",
  expanded: ["리튬이온배터리", "열폭주", "발생가스"],
  docs: {
    d1: { title: "리튬이온배터리 화재 감정 표준작업절차 (가상 SOP-B12)", grade: 3, gradeLabel: "기관 SOP", fmt: "HWPX", pages: 14, year: 2024, kind: "page" },
    d2: { title: "배터리 열폭주와 발생 가스 — 교육자료 (가상)", grade: 5, gradeLabel: "교육자료", fmt: "PPTX", pages: 32, year: 2025, kind: "slide" },
    d3: { title: "전기차 충전 중 화재 감정 사례 (가상 감정서 25-031)", grade: 4, gradeLabel: "감정서·사례", fmt: "PDF", pages: 9, year: 2025, kind: "page" },
    d4: { title: "에너지저장장치 화재안전기준 해설 (가상 표준)", grade: 2, gradeLabel: "표준", fmt: "PDF", pages: 40, year: 2023, kind: "page" },
    d5: { title: "열폭주 가스 시험 결과표 (합성 엑셀)", grade: 7, gradeLabel: "기타", fmt: "XLSX", pages: 5, year: 2026, kind: "page" },
    d6: { title: "셀 벤팅 가스 조성 측정 — 학회 발표 (가상)", grade: 6, gradeLabel: "학회·발표", fmt: "PPT", pages: 18, year: 2022, kind: "slide" },
    d7: { title: "축전지실 화재 조사 보고서 스캔본 (가상, 1998)", grade: 4, gradeLabel: "감정서·사례", fmt: "PDF(스캔)", pages: 22, year: 1998, kind: "page" },
  },
  hits: [
    { doc: "d2", page: 12, snippet: "<b>열폭주</b> 시 수소(H₂), 일산화탄소(CO), 이산화탄소(CO₂)가 주로 발생하며 충전상태(SOC)가 높을수록 농도가 커진다.", fig: true },
    { doc: "d1", page: 6, snippet: "현장에서 <b>발생 가스</b>를 채취할 때는 셀 상부 벤팅 위치를 먼저 확인하고 시료 용기를 밀봉한다." },
    { doc: "d5", page: 2, snippet: "시험번호 T-07 SOC 100% 최고온도 781℃ H₂ 9090ppm CO 11280ppm …" },
    { doc: "d3", page: 4, snippet: "충전 중 셀 팽창 후 백색 연기 — <b>열폭주</b> 진행 단계와 일치. 차량 하부 팩에서 발화." },
    { doc: "d6", page: 7, snippet: "NCM 셀과 LFP 셀의 벤팅 <b>가스 조성</b> 비교 그래프. LFP는 발생량이 적고 시작 온도가 높다.", fig: true },
    { doc: "d4", page: 18, snippet: "배터리실에는 가연성 <b>가스</b> 감지기를 설치하고 배기 설비를 연동한다.", },
    { doc: "d7", page: 3, snippet: "축전지 과충전으로 수소가 체류하여 착화된 것으로 판단됨 …", ocr: true },
    { doc: "d1", page: 7, snippet: "채취한 가스는 GC-TCD로 분석하며 분석 전까지 직사광선을 피해 보관한다." },
  ],
  // 답변: 문장별 근거 번호 → evidence[n]
  answer: [
    { kind: "summary", text: "열폭주 때는 주로 수소, 일산화탄소, 이산화탄소가 나오고, 충전상태가 높을수록 농도가 커집니다.", cites: [1, 3] },
    { kind: "quote", text: "현장에서 발생 가스를 채취할 때는 셀 상부 벤팅 위치를 먼저 확인하고 시료 용기를 밀봉한다.", cites: [2] },
    { kind: "summary", text: "LFP 셀은 NCM 셀보다 가스 발생량이 적고 열폭주가 시작되는 온도가 높게 측정됐습니다.", cites: [4] },
    { kind: "summary", text: "채취한 가스는 기체크로마토그래프(GC-TCD)로 분석합니다.", cites: [5] },
  ],
  evidence: {
    1: { doc: "d2", page: 12, hl: [38, 14] },
    2: { doc: "d1", page: 6, hl: [30, 9] },
    3: { doc: "d5", page: 2, hl: [22, 18] },
    4: { doc: "d6", page: 7, hl: [55, 20] },
    5: { doc: "d1", page: 7, hl: [46, 8] },
  },
  pageText: {
    "d2:12": "열폭주 시 발생 가스 — <mark>수소(H₂), 일산화탄소(CO), 이산화탄소(CO₂)가 주로 발생하며 충전상태(SOC)가 높을수록 농도가 커진다.</mark> 메탄·에틸렌은 소량. (그래프: SOC별 평균 농도)",
    "d1:6": "6. 시료 채취 — <mark>현장에서 발생 가스를 채취할 때는 셀 상부 벤팅 위치를 먼저 확인하고 시료 용기를 밀봉한다.</mark> 채취 위치·시각을 기록한다. [사진 4] 벤팅 흔적이 있는 셀 상부.",
    "d1:7": "7. 분석 — <mark>채취한 가스는 GC-TCD로 분석하며</mark> 분석 전까지 직사광선을 피해 보관한다.",
    "d5:2": "시험번호 · 셀 · SOC · 최고온도 · H₂ · CO · CO₂ … <mark>T-07 NCM-가상A 100% 781℃ 9090 11280 33280</mark>",
    "d6:7": "<mark>NCM 셀과 LFP 셀의 벤팅 가스 조성 비교. LFP는 발생량이 적고 시작 온도가 높다.</mark>",
  },
  captions: {
    "d1:6": [{ label: "사진 4", text: "벤팅 흔적이 있는 셀 상부", ref: "본문 6.2 ‘사진 4와 같이 …’" }],
    "d2:12": [{ label: "그림 3", text: "SOC별 평균 가스 농도 그래프", ref: "슬라이드 노트: 축 단위 ppm" }],
  },
  recall: [
    { product: "휴대용 보조배터리 PB-20 (가상전자)", reason: "셀 과열로 화재 우려", action: "무상 수거·환불", agency: "국가기술표준원(가상 레코드)", date: "2026-03-12", synced: "2026-11-26 06:00" },
  ],
  history: [
    { q: "리튬이온배터리 열폭주 때 나오는 가스", when: "방금" },
    { q: "부탄캔 상부경판 홈 형태 종류", when: "10분 전" },
    { q: "전기적 용융흔 단면 관찰 사진", when: "어제" },
    { q: "DPF 과열 차량화재 감정", when: "어제" },
  ],
  facets: {
    grade: [["표준", 3], ["기관 SOP", 9], ["감정서·사례", 6], ["교육자료", 11], ["학회·발표", 4], ["기타", 2]],
    field: [["배터리", 21], ["전기", 8], ["차량", 5], ["가스", 3]],
    year: [["2025~", 14], ["2020~2024", 12], ["2010~2019", 6], ["~2009", 3]],
  },
};

// ── 그리기 도우미 ──
function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

// 문서·쪽마다 다른 모양의 가짜 페이지 (선·제목·그림 상자). hl=[top%, height%] 형광펜 상자.
function pageHTML(docId, pageNo, hl) {
  const d = MOCK.docs[docId];
  let seed = [...(docId + pageNo)].reduce((a, c) => a * 31 + c.charCodeAt(0), 7) >>> 0;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) >>> 0) % 1000) / 1000;
  const slide = d.kind === "slide";
  const parts = [];
  let y = slide ? 10 : 7;
  parts.push(`<div class="hd" style="top:${y}%;width:${30 + rnd() * 30}%"></div>`);
  y += slide ? 12 : 6;
  const hasFig = MOCK.hits.some((h) => h.doc === docId && h.page === pageNo && h.fig) || rnd() > 0.7;
  while (y < 90) {
    if (hasFig && y > 30 && !parts.some((p) => p.includes("fig"))) {
      const h = slide ? 40 : 22;
      parts.push(`<div class="fig" style="top:${y}%;height:${h}%"><span>그래프</span></div>`);
      y += h + 4;
      continue;
    }
    const w = 60 + rnd() * 30;
    parts.push(`<div class="ln" style="top:${y}%;right:${100 - 9 - w * 0.82}%"></div>`);
    y += slide ? 7 : 3.2;
  }
  if (hl) parts.push(`<div class="hl" style="top:${hl[0]}%;height:${hl[1]}%"></div>`);
  return `<div class="page${slide ? " slide" : ""}" role="img" aria-label="${esc(d.title)} ${pageNo}쪽 미리보기">${parts.join("")}</div>`;
}

function gradeBadge(d) { return `<span class="grade g${d.grade}">${esc(d.gradeLabel)}</span>`; }

function hitHTML(h, i) {
  const d = MOCK.docs[h.doc];
  return `<article class="hit" data-i="${i}" tabindex="0">
    <div class="thumb">${pageHTML(h.doc, h.page)}</div>
    <div><div class="title">${esc(d.title)}</div>
      <div class="meta">${gradeBadge(d)}<span>${h.page}쪽 / ${d.pages}</span><span>${d.fmt}</span><span>${d.year}</span>${h.ocr ? '<span class="tag-ocr" title="원문이 아니라 AI가 이미지에서 읽은 글자">OCR(AI 판독)</span>' : ""}</div>
      <div class="snippet">${h.snippet}</div></div></article>`;
}

function answerHTML() {
  const sents = MOCK.answer.map((s) => `<p class="sent ${s.kind}"><span class="kind">${s.kind === "quote" ? "원문 인용" : "AI 요약"}</span><span class="txt">${esc(s.text)}</span>${s.cites.map((n) => `<button class="cite" data-n="${n}" title="근거 ${n} 열기">${n}</button>`).join("")}</p>`).join("");
  return `<section class="answer" aria-label="답변">
    <div class="answer-head"><h3>답변</h3><span class="note">로컬 AI가 검색된 근거 안에서만 작성 · gemma4:31b · 24초</span></div>
    ${sents}
    <p class="foot">근거 번호를 누르면 그 페이지가 열립니다. 「원문 인용」은 원문과 글자가 같은지 확인한 문장입니다.</p></section>`;
}

function recallHTML() {
  return `<aside class="recall" aria-label="리콜 정보"><h4>관련 리콜 <span class="muted" style="font-weight:400">공공 리콜 DB · 로컬 사본</span></h4>
    ${MOCK.recall.map((r) => `<div class="item"><b>${esc(r.product)}</b><br>${esc(r.reason)} — ${esc(r.action)}<div class="src">${esc(r.agency)} · 공표 ${r.date} · 동기화 ${r.synced}</div></div>`).join("")}
    <p class="limit">기업 자율 무상수리·부품 교체는 공공 리콜 DB에 없을 수 있습니다.</p></aside>`;
}

function historyHTML() {
  return `<nav class="history" aria-label="검색 이력">${MOCK.history.map((h) => `<a href="#"><span class="when">${h.when}</span>${esc(h.q)}</a>`).join("")}</nav>`;
}

function facetHTML(key, title, type = "checkbox") {
  return `<fieldset class="facet" style="border:0;padding:0;margin:0"><h4>${title}</h4>${MOCK.facets[key].map(([v, n]) => `<label><input type="${type}" name="${key}"> ${esc(v)}<span class="n">${n}</span></label>`).join("")}</fieldset>`;
}

function captionsHTML(key) {
  const caps = MOCK.captions[key] || [];
  if (!caps.length) return '<p class="muted" style="margin:0;font-size:12px">이 쪽에 연결된 사진·그림이 없습니다.</p>';
  return caps.map((c) => `<div class="caption-link"><b>${esc(c.label)}</b><span class="t">${esc(c.text)}</span><span class="muted">${esc(c.ref)}</span></div>`).join("");
}

function topbarHTML(extra = "") {
  return `<header class="topbar">
    <a class="brand" href="#" aria-label="샅샅 처음으로"><img src="../shared/logo.svg" alt=""><span class="word">샅샅</span></a>
    <div class="grow">${extra}</div>
    <div class="meta"><span class="pill mock" title="화면 시안입니다. 문서·수치는 모두 가상입니다">목업 · 가상 데이터</span><span class="pill off" title="외부 모델로는 자료를 보내지 않습니다">외부 모델 꺼짐</span><span>문서 1,110건</span><span>reviewer01</span><a href="../shared/admin.html">관리</a></div>
  </header>`;
}
