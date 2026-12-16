import { $, $$, state, api, toast, esc, assetById, savePrefs } from "./state.js";

import { setBusy } from "./composer.js";

import { jobVideos } from "./jobs.js";

const RUN_STATUS = { queued: "排队中", planning: "规划中", generating: "生成中", done: "完成", error: "失败" };
const SEG_STATUS = { waiting: "等待", rewriting: "改写提示词", generating: "生成中", done: "完成" };

export async function startAgent() {
  if (state.busy) return;
  const prompt = $("#prompt").value.trim();
  if (!prompt) throw new Error("请写一句你想要的短片");
  const images = state.tray.filter(t => assetById(t.id)?.kind === "image").map(t => t.id);
  // the planner sees 图片1..N in tray order, so "@图片2" in the instruction already means the right picture
  setBusy(true, "送出中…");
  try {
    await api("api/agent/start", {
      instruction: prompt, images, total: +$("#agentSeconds").value, aspect: state.aspect,
      resolution: state.resolution, intensity: state.intensity, planner: $("#agentPlanner").value,
      fast: $("#fastMode").checked,
    });
    toast("短片已提交 🤖");
    loadRuns();
  } finally {
    setBusy(false);
  }
}

function runCard(r) {
  const plan = r.plan || {};
  const meta = r.plan_meta;
  const segs = (plan.segments || []).map((s, i) => {
    const st = (r.segments || [])[i]?.status || "waiting";
    const lines = (s.dialogue || []).filter(d => d.line).map(d => `<div class="line">${esc(d.who)}：「${esc(d.line)}」</div>`).join("");
    return `<div class="aseg"><div><div class="sno">第 ${i + 1} 段</div><div>${s.seconds}s</div><span class="sst ${st}">${SEG_STATUS[st] || st}</span></div>
      <div>${esc(s.action)}${lines}<div class="hint">结尾：${esc(s.end_state)}</div></div></div>`;
  }).join("");
  const fin = r.final && jobVideos(r.final)[0];
  return `<div class="run" data-id="${r.id}">
    <div class="run-head"><h3>${esc(plan.title || r.instruction.slice(0, 30))}</h3>
      <div class="run-actions">
        ${fin ? `<a class="pill small" href="${esc(fin.url)}" download="${esc(fin.name)}">⬇ 下载</a>` : ""}
        <button class="pill small" data-ract="del" title="删除此短片剧本记录">删除</button>
      </div></div>
    ${plan.logline ? `<div class="logline">${esc(plan.logline)}</div>` : ""}
    <div class="rmeta"><span>${RUN_STATUS[r.status] || r.status}</span><span>${r.total} 秒</span><span>${r.aspect} ${r.resolution}</span>
      <span>${r.planner === "gemini" ? "💎 Gemini" : "🧠 本地 MoE"}</span>
      <span>${r.fast === false ? "全画质" : "快速"}</span>
      ${meta ? `<span>规划 ${meta.seconds} 秒・${meta.rounds} 轮</span>` : ""}</div>
    ${r.error ? `<div class="error">${esc(r.error)}</div>` : ""}
    ${fin ? `<video controls preload="metadata" src="${esc(fin.url)}"></video>` : ""}
    ${segs}
    ${r.status === "planning" || r.status === "generating" ? `<div class="revise"><button class="pill small" data-ract="stop">停止</button></div>` :
      r.plan && r.status !== "queued" ? `<div class="revise"><input placeholder="想改什么？例：第二段改成下雨，她撑着伞" maxlength="200"><button class="pill small blue" data-ract="revise">✏️ 修改</button></div>` : ""}
    <div class="rlog">${(r.log || []).slice(-4).map(l => esc(l[1])).join("<br>")}</div></div>`;
}

let pollTimer;
let pollSequence = 0;
let failures = 0;
const pendingDeletes = new Set();

export async function loadRuns(force = false) {
  clearTimeout(pollTimer);
  const sequence = ++pollSequence;
  if (state.top !== "agent") return;
  let runs;
  try {
    runs = await api("api/agent/runs");
  } catch {
    if (sequence !== pollSequence || state.top !== "agent") return;
    const delay = Math.min(30000, 5000 * 2 ** failures);
    failures = Math.min(failures + 1, 3);
    pollTimer = setTimeout(() => loadRuns(force), delay);
    return;
  }
  if (sequence !== pollSequence || state.top !== "agent") return;
  failures = 0;
  const panel = $("#agentPanel");
  const visibleRuns = runs.filter(run => !pendingDeletes.has(run.id));
  const html = visibleRuns.slice(0, 10).map(runCard).join("") || `<div class="hint">还没有短片。放几张参考图、写一句话，按「🤖 开始做短片」。</div>`;
  // keep a typed revision and a playing video intact: only redraw when something changed
  const el = document.activeElement;
  const typing = !force && panel.contains(el) && el.tagName === "INPUT" && el.value;
  const playing = !force && $$("video", panel).some(v => !v.paused);
  if (panel.dataset.html !== html && !typing && !playing) { panel.innerHTML = html; panel.dataset.html = html; }
  const active = runs.some(r => ["queued", "planning", "generating"].includes(r.status));
  pollTimer = setTimeout(loadRuns, active ? 3000 : 15000);
}

export function bindAgent() {
  $("#btnAgent").addEventListener("click", () => startAgent().catch(e => toast(e.message, true)));
  $("#agentSeconds").addEventListener("input", e => { $("#agentSecondsVal").textContent = e.target.value; savePrefs(); });
  $("#agentPanel").addEventListener("click", async e => {
    const run = e.target.closest(".run")?.dataset.id;
    const act = e.target.dataset.ract;
    if (!run || !act) return;
    if (act === "revise") {
      const input = e.target.closest(".run").querySelector(".revise input");
      if (!input.value.trim()) return toast("写一句想怎么改", true);
      api("api/agent/revise", { id: run, message: input.value.trim() }).then(() => { input.value = ""; toast("修改已提交"); loadRuns(true); })
        .catch(err => toast(err.message, true));
    }
    if (act === "stop") api("api/agent/stop", { id: run }).then(() => toast("会在这一段做完后停下")).catch(err => toast(err.message, true));
    if (act === "del") {
      const card = e.target.closest(".run");
      const panel = $("#agentPanel");
      const next = card.nextElementSibling;
      pendingDeletes.add(run);
      card.remove();
      panel.dataset.html = "";
      try {
        await api("api/agent/delete", { id: run });
        pendingDeletes.delete(run);
        loadRuns();
        toast("已删除短片剧本");
      } catch (err) {
        pendingDeletes.delete(run);
        panel.querySelector(":scope > .hint")?.remove();
        panel.insertBefore(card, next?.parentElement === panel ? next : null);
        panel.dataset.html = "";
        loadRuns(true);
        toast(err.message, true);
      }
    }
  });
  $("#agentPlanner").addEventListener("change", savePrefs);
}
