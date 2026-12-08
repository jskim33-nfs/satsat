"use strict";
// 관리 화면: 자료 갱신(지금 갱신 버튼·진행 단계), 자료 현황, 최근 갱신 기록. 서버 값은 textContent로만.
const STAGES = [
  ["index", "변환·추출"],
  ["ocr", "OCR"],
  ["figures", "그림 설명"],
  ["embed", "임베딩"],
  ["sources", "외부 자료"],
];
let hasSources = false; // 팩에 외부 자료 연계가 없으면 그 단계는 안 보인다
const TRIGGERS = { schedule: "매일 자동", button: "지금 갱신", manual: "명령어" };
const STATUS = { running: "진행 중", done: "완료", failed: "일부 실패", stopped: "중단" };
const btn = document.getElementById("run-update");
const msg = document.getElementById("update-msg");
let timer = null;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function when(ts) {
  if (!ts) return "-";
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function dur(sec) {
  if (sec === null || sec === undefined) return "-";
  const s = Math.round(sec);
  if (s < 60) return `${s}초`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}분 ${s % 60}초` : `${Math.floor(m / 60)}시간 ${m % 60}분`;
}

function renderStages(run) {
  const ol = document.getElementById("stages");
  ol.replaceChildren();
  if (!run) return;
  const byStage = new Map(run.steps.map((s) => [s.stage, s]));
  for (const [key, label] of STAGES) {
    const step = byStage.get(key);
    if (key === "sources" && !hasSources && !step) continue;
    let state = "wait";
    let note = "대기";
    if (step) {
      state = step.ok ? "ok" : "fail";
      note = step.ok ? dur(step.seconds) : `실패 (${step.error || "오류"})`;
    } else if (run.stage === key) {
      state = "now";
      note = "진행 중…";
    }
    const li = el("li", `stage ${state}`);
    li.append(el("span", "name", label), el("span", "note", note));
    ol.append(li);
  }
}

function renderStats(d) {
  const dl = document.getElementById("stats");
  dl.replaceChildren();
  const files = d.files || {};
  const rows = [
    ["색인된 문서", `${d.documents}건`],
    ["처리 대기", `${(files.pending || 0) + (files.running || 0)}건`],
    ["처리 실패", `${files.failed || 0}건`],
    ["OCR 판독", `${d.ocr.done} / ${d.ocr.target}쪽 (일치도 낮음 ${d.ocr.low_agreement})`],
    ["그림 설명", `${d.figures.described}쪽 (확인한 쪽 ${d.figures.done})`],
  ];
  for (const [k, v] of rows) dl.append(el("dt", "", k), el("dd", "", v));
}

function renderRuns(runs) {
  const tb = document.getElementById("runs");
  tb.replaceChildren();
  if (!runs.length) {
    const tr = el("tr");
    const td = el("td", "muted", "아직 갱신 기록이 없습니다.");
    td.colSpan = 5;
    tr.append(td);
    tb.append(tr);
    return;
  }
  for (const r of runs) {
    const tr = el("tr");
    const secs = r.finished_at ? r.finished_at - r.started_at : null;
    const steps = r.steps.map((s) => `${s.label} ${s.ok ? "✓" : "✗"}`).join(" · ");
    tr.append(
      el("td", "", when(r.started_at)),
      el("td", "", TRIGGERS[r.trigger] || r.trigger),
      el("td", `result ${r.status}`, STATUS[r.status] || r.status),
      el("td", "", r.status === "running" ? "진행 중" : dur(secs)),
      el("td", "muted", steps || "-"),
    );
    tb.append(tr);
  }
}

async function refresh() {
  let d;
  try {
    d = await api("/api/admin/update");
  } catch (e) {
    msg.textContent = e.message;
    return;
  }
  document.getElementById("schedule").textContent = d.schedule;
  const run = d.running;
  btn.disabled = !!run;
  if (run) {
    msg.textContent = `갱신 진행 중 — ${run.stage_label || "준비"} (${when(run.started_at)} 시작). 끝나면 검색에 자동으로 반영됩니다.`;
  } else if (d.recent.length) {
    const last = d.recent[0];
    const pending = last.id > d.loaded_run && last.status !== "stopped";
    msg.textContent = `마지막 갱신: ${when(last.finished_at || last.started_at)} · ${STATUS[last.status] || last.status}`
      + (pending ? " · 검색 반영 대기 중 (1분 안에 반영)" : "");
  } else {
    msg.textContent = "아직 갱신한 적이 없습니다.";
  }
  renderStages(run || d.recent[0] || null);
  renderStats(d);
  renderRuns(d.recent);
  clearTimeout(timer);
  timer = setTimeout(refresh, run ? 5000 : 30000);
}

// ───────── 점검 목록 ─────────
const FLAG_LABELS = {
  fallback_engine: "대체 변환기로 변환",
  page_count_unverified: "원본 쪽 수 확인 못 함",
  page_count_mismatch: "쪽 수가 원본과 다름",
  many_blank_pages: "빈 쪽이 절반 이상",
  all_blank: "모든 쪽이 빈 쪽",
  no_text_layer: "글자 레이어 없음 (스캔)",
  pdf_security_handler: "권한 제한 PDF",
};
const GROUPS_PAGE = 30;
let allGroups = [];
let shownGroups = GROUPS_PAGE;

function fileCell(path) {
  const td = el("td", "path", path.split(/[\\/]/).pop());
  td.title = path; // 전체 경로는 마우스를 올리면
  return td;
}

function viewLink(docId, page) {
  const td = el("td");
  const a = el("a", "", "보기");
  a.href = `/view?${new URLSearchParams({ doc: docId, page: String(page) })}`;
  td.append(a);
  return td;
}

function emptyRow(tb, cols, text) {
  const tr = el("tr");
  const td = el("td", "muted", text);
  td.colSpan = cols;
  tr.append(td);
  tb.append(tr);
}

async function loadProblems() {
  let d;
  try {
    d = await api("/api/admin/problems");
  } catch (e) {
    return;
  }
  document.getElementById("fail-n").textContent = d.failures_total;
  document.getElementById("quality-n").textContent = d.quality_total;
  document.getElementById("ocr-n").textContent = d.ocr_low.length;
  const fails = document.getElementById("fails");
  fails.replaceChildren();
  for (const f of d.failures) {
    const tr = el("tr");
    tr.append(fileCell(f.path), el("td", "", (f.format || "").toUpperCase()), el("td", "", f.error));
    fails.append(tr);
  }
  if (!d.failures.length) emptyRow(fails, 3, "실패한 파일이 없습니다.");
  const q = document.getElementById("quality");
  q.replaceChildren();
  for (const r of d.quality) {
    const tr = el("tr");
    const pages = r.native_pages && r.native_pages !== r.pages ? `${r.pages} (원본 ${r.native_pages})` : String(r.pages);
    tr.append(fileCell(r.path), el("td", "", pages),
      el("td", "", r.flags.map((f) => FLAG_LABELS[f] || f).join(", ")), viewLink(r.doc_id, 1));
    q.append(tr);
  }
  if (!d.quality.length) emptyRow(q, 4, "품질 의심 문서가 없습니다.");
  const o = document.getElementById("ocr-low");
  o.replaceChildren();
  for (const r of d.ocr_low) {
    const tr = el("tr");
    tr.append(fileCell(r.path), el("td", "", `${r.page_no}쪽`),
      el("td", "", `${Math.round(r.agreement * 100)}%`), viewLink(r.doc_id, r.page_no));
    o.append(tr);
  }
  if (!d.ocr_low.length) emptyRow(o, 4, "일치도가 낮은 쪽이 없습니다.");
}

// ───────── 같은 내용 묶음 ─────────
async function regroup(action, docId, button) {
  button.disabled = true;
  try {
    const r = await api(`/api/admin/groups/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Satsat": "1" },
      body: JSON.stringify({ doc_id: docId }),
    });
    msg.textContent = `${action === "split" ? "묶음에서 뺐습니다" : "되돌렸습니다"} · 묶음 ${r.groups}개 (문서 ${r.grouped_docs}건)`;
  } catch (e) {
    msg.textContent = e.message;
  }
  await loadGroups();
}

function renderGroups() {
  const box = document.getElementById("groups");
  box.replaceChildren();
  const term = document.getElementById("group-filter").value.trim().toLowerCase();
  const list = term
    ? allGroups.filter((g) => g.some((m) => m.path.toLowerCase().includes(term)))
    : allGroups;
  for (const g of list.slice(0, shownGroups)) {
    const det = el("details", "group");
    const name = g[0].path.split(/[\\/]/).pop();
    const sum = el("summary");
    sum.append(el("span", "path", name), el("span", "muted", ` 외 ${g.length - 1}건 · ${[...new Set(g.map((m) => m.fmt))].join("·")}`));
    det.append(sum);
    const table = el("table", "admin-table");
    const tb = el("tbody");
    for (const m of g) {
      const tr = el("tr");
      const act = el("td");
      const b = el("button", "link", "묶음에서 빼기");
      b.type = "button";
      b.addEventListener("click", () => regroup("split", m.doc_id, b));
      act.append(b);
      tr.append(fileCell(m.path), el("td", "", m.fmt), el("td", "", m.pages ? `${m.pages}쪽` : ""), viewLink(m.doc_id, 1), act);
      tb.append(tr);
    }
    table.append(tb);
    det.append(table);
    box.append(det);
  }
  if (!list.length) box.append(el("p", "muted", term ? "찾는 이름의 묶음이 없습니다." : "묶인 문서가 없습니다."));
  document.getElementById("more-groups").hidden = list.length <= shownGroups;
}

async function loadGroups() {
  let d;
  try {
    d = await api("/api/admin/groups");
  } catch (e) {
    return;
  }
  allGroups = d.groups;
  document.getElementById("group-n").textContent = `${d.groups.length}개 (문서 ${d.groups.reduce((n, g) => n + g.length, 0)}건)`;
  renderGroups();
  const sb = document.getElementById("splits");
  sb.replaceChildren();
  for (const s of d.split_docs) {
    const tr = el("tr");
    const act = el("td");
    const b = el("button", "link", "되돌리기");
    b.type = "button";
    b.addEventListener("click", () => regroup("unsplit", s.doc_id, b));
    act.append(b);
    tr.append(fileCell(s.path), el("td", "", s.fmt), act);
    sb.append(tr);
  }
  document.getElementById("splits-box").hidden = !d.split_docs.length;
}

document.getElementById("group-filter").addEventListener("input", () => { shownGroups = GROUPS_PAGE; renderGroups(); });
document.getElementById("more-groups").addEventListener("click", () => { shownGroups += GROUPS_PAGE; renderGroups(); });

// ───────── 외부 자료 연계 ─────────
async function loadSources() {
  const box = document.getElementById("sources");
  box.replaceChildren();
  let d;
  try {
    d = await api("/api/admin/sources");
  } catch (e) {
    return;
  }
  hasSources = d.sources.length > 0;
  if (!d.sources.length) {
    box.append(el("p", "muted", "아직 연결된 외부 자료가 없습니다. 도메인 팩(pack.yaml)의 sources에 연계를 추가하면 여기서 동기화 상태를 봅니다."));
    return;
  }
  const ul = el("ul", "plain");
  for (const s of d.sources) {
    const name = s.label ? `${s.label} (${s.agency})` : s.name;
    let state;
    if (s.load_error) state = `커넥터 오류: ${s.load_error}`;
    else if (!s.last_ok) state = s.error ? `동기화 실패: ${s.error}` : "아직 동기화 전 — 다음 갱신 때 받습니다";
    else {
      state = `저장 ${s.records.toLocaleString()}건 · 최근 공표 ${s.latest_published || "-"} · 마지막 동기화 ${when(s.last_ok)}`;
      if (s.error) state += ` · 최근 시도 실패: ${s.error}`;
    }
    ul.append(el("li", "", `${name} — ${state}`));
  }
  box.append(ul);
  box.append(el("p", "muted", "매일 밤 자료 갱신 때 함께 받습니다 ('지금 갱신'도 같음). 검색할 때는 이 PC에 받아 둔 것만 보고, 질문은 밖으로 보내지 않습니다."));
}

// ───────── AI 모델 대기 시간 ─────────
const standbySel = document.getElementById("standby");
const standbyMsg = document.getElementById("standby-msg");
async function loadStandby() {
  let d;
  try {
    d = await api("/api/admin/standby");
  } catch (e) {
    standbyMsg.textContent = e.message;
    return;
  }
  standbySel.replaceChildren();
  for (const c of d.choices) {
    const o = el("option", "", c.label);
    o.value = c.value;
    o.selected = c.value === d.value;
    standbySel.append(o);
  }
}
document.getElementById("standby-save").addEventListener("click", async () => {
  standbyMsg.textContent = "저장하는 중…";
  try {
    await api("/api/admin/standby", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Satsat": "1" },
      body: JSON.stringify({ value: standbySel.value }),
    });
    standbyMsg.textContent = standbySel.value === "5m"
      ? "저장했습니다."
      : "저장했습니다. 모델을 미리 올리는 중입니다(1분 안쪽).";
  } catch (e) {
    standbyMsg.textContent = e.message;
  }
});

btn.addEventListener("click", async () => {
  btn.disabled = true;
  msg.textContent = "갱신을 시작하는 중…";
  try {
    await api("/api/admin/update", { method: "POST", headers: { "X-Satsat": "1" } });
  } catch (e) {
    msg.textContent = e.message;
  }
  setTimeout(refresh, 1500);
});

initHeader().then(() => {
  loadSources().finally(refresh); // 외부 자료 단계 표시 여부를 먼저 알고 그린다
  loadProblems();
  loadGroups();
  loadStandby();
});
