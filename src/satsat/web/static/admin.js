"use strict";
// 관리 화면: 자료 갱신(지금 갱신 버튼·진행 단계), 자료 현황, 최근 갱신 기록. 서버 값은 textContent로만.
const STAGES = [
  ["index", "변환·추출"],
  ["ocr", "OCR"],
  ["figures", "그림 설명"],
  ["embed", "임베딩"],
];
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

initHeader().then(refresh);
