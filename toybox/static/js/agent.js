import { $, $$, state, api, fmtEta, pollDriveSync, toast, chooseDialog, esc, assetById, savePrefs } from "./state.js";

import { setBusy } from "./composer.js";

import { jobVideos } from "./jobs.js";

const RUN_STATUS = { queued: "排队中", planning: "规划中", planned: "待开拍", generating: "生成中", done: "完成", stopped: "已停止", error: "失败" };
const SEG_STATUS = { waiting: "等待", rewriting: "改写提示词", generating: "生成中", done: "完成" };
const PLANNER_LABEL = { gemini: "💎 Gemini", openai: "🔌 OpenAI 端点", local: "🧸 本地 9B" };
const activeRun = r => ["queued", "planning", "generating"].includes(r.status);
let renderedRuns = new Map();

export async function startAgent(planOnly = false) {
  if (state.busy) return;
  const prompt = $("#prompt").value.trim();
  if (!prompt) throw new Error("请写一句你想要的短片");
  const images = state.tray.filter(t => assetById(t.id)?.kind === "image").map(t => t.id);
  // the planner sees 图片1..N in tray order, so "@图片2" in the instruction already means the right picture
  setBusy(true, "送出中…");
  try {
    await api("api/agent/start", {
      instruction: prompt, images, total: +$("#agentSeconds").value, aspect: state.aspect,
      resolution: state.resolution, intensity: state.intensity, skill: $("#skill").value,
      planner: $("#agentPlanner").value, fast: $("#fastMode").checked, plan_only: planOnly,
    });
    pollDriveSync(true);
    toast(planOnly ? "正在生成剧本预览 📋" : "短片已提交 🤖");
    loadRuns(true);
  } finally {
    setBusy(false);
  }
}

function runCard(r) {
  const plan = r.plan || {};
  const meta = r.plan_meta;
  const segs = (plan.segments || []).map((s, i) => {
    const seg = (r.segments || [])[i] || {};
    const st = seg.status || "waiting";
    const lines = (s.dialogue || []).filter(d => d.line).map(d => `<div class="line">${esc(d.who)}：「${esc(d.line)}」</div>`).join("");
    const prog = st === "generating" && seg.progress
      ? `<div class="seg-prog"><div class="bar"><i style="width:${Math.min(100, Math.max(0, seg.progress.percent || 0))}%"></i></div><span class="hint">${seg.progress.percent || 0}% · ${esc(fmtEta(seg.progress.eta))}</span></div>`
      : "";
    const refs = (s.refs || []).map(x => `<span class="sref">@${esc(String(x).replace(/^@/, ""))}</span>`).join("");
    const btns = [];
    if (st === "done" && seg.preview_url) btns.push(`<button class="pill small mint" data-ract="preview-seg" data-url="${esc(seg.preview_url)}">▶ 预览</button>`);
    if (!activeRun(r)) btns.push(`<button class="pill small" data-ract="edit-seg" data-seg="${i}">编辑</button>`);
    return `<div class="aseg"><div><div class="sno">第 ${i + 1} 段</div><div>${s.seconds}s</div><span class="sst ${st}">${SEG_STATUS[st] || st}</span>${btns.length ? `<div class="seg-btns">${btns.join("")}</div>` : ""}</div>
      <div>${refs ? `<div class="srefs">${refs}</div>` : ""}${esc(s.action)}${lines}<div class="hint">结尾：${esc(s.end_state)}</div>${prog}</div></div>`;
  }).join("");
  const chars = ((plan.bible && plan.bible.characters) || [])
    .filter(c => c && (c.name || c.ref))
    .map(c => `${esc(c.name || "")}${c.ref ? `（@${esc(String(c.ref).replace(/^@/, ""))}）` : ""}`)
    .join(" · ");
  const fin = r.final && jobVideos(r.final)[0];
  const hasDoneSeg = (r.segments || []).some(s => s?.status === "done");
  return `<div class="run" data-id="${r.id}">
    <div class="run-head"><h3>${esc(plan.title || r.instruction.slice(0, 30))}</h3>
      <div class="run-actions">
        ${r.status === "planned" ? `<button class="pill small blue" data-ract="confirm">🎬 确认开拍</button>` : ""}
        ${r.status === "error" || r.status === "stopped" ? `<button class="pill small yellow" data-ract="retry">${hasDoneSeg ? "↻ 继续生成" : "↻ 重试"}</button>` : ""}
        ${fin ? `<a class="pill small" href="${esc(fin.url)}" download="${esc(fin.name)}">⬇ 下载</a>` : ""}
        <button class="pill small" data-ract="del" title="删除此短片剧本记录">删除</button>
      </div></div>
    ${plan.logline ? `<div class="logline">${esc(plan.logline)}</div>` : ""}
    ${chars ? `<div class="hint" style="margin-bottom:6px">角色绑定：${chars}</div>` : ""}
    <div class="rmeta"><span>${RUN_STATUS[r.status] || r.status}</span><span>${r.total} 秒</span><span>${r.aspect} ${r.resolution}</span>
      <span>${PLANNER_LABEL[r.planner] || esc(r.planner || "")}</span>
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
let refreshLibrary;
let previousPlanTitles;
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
  const planTitles = new Map(runs.map(run => [run.id, String(run.plan?.title || "").trim()]));
  const renamedFolder = runs.some(run => {
    const title = planTitles.get(run.id);
    if (!run.folder || !title || previousPlanTitles?.get(run.id) === title) return false;
    const folder = state.folders.find(f => f.id === run.folder);
    const name = [...`🤖 ${title}`].slice(0, 40).join("");
    return folder ? folder.name !== name : Boolean(previousPlanTitles);
  });
  previousPlanTitles = planTitles;
  if (renamedFolder) refreshLibrary().catch(() => {});
  const panel = $("#agentPanel");
  const visibleRuns = runs.filter(run => !pendingDeletes.has(run.id)).slice(0, 10);
  const html = visibleRuns.map(runCard).join("") || `<div class="hint">还没有短片。放几张参考图、写一句话，按「🤖 开始做短片」。</div>`;
  // keep a typed revision and a playing video intact: only redraw when something changed
  const el = document.activeElement;
  const typing = !force && panel.contains(el) && el.tagName === "INPUT" && el.value;
  const playing = !force && $$("video", panel).some(v => !v.paused);
  if (panel.dataset.html !== html && !typing && !playing && !$(".seg-edit", panel)) {
    panel.innerHTML = html;
    panel.dataset.html = html;
    renderedRuns = new Map(visibleRuns.map(run => [run.id, run]));
  }
  const active = runs.some(activeRun);
  pollTimer = setTimeout(loadRuns, active ? 3000 : 15000);
}

function editSegment(id, index, card) {
  if ($(".seg-edit", $("#agentPanel"))) return;
  const runObj = renderedRuns.get(id);
  const segment = runObj?.plan?.segments[index];
  if (!segment) return;
  const planned = runObj?.status === "planned";
  const form = document.createElement("form");
  form.className = "aseg seg-edit";
  form.innerHTML = `<label>秒数 <input name="seconds" type="number" min="4" max="15" step="any" required value="${esc(segment.seconds)}"></label>
    <label>画面动作 <textarea name="action" required>${esc(segment.action)}</textarea></label>
    <label>结尾状态 <textarea name="end_state" required>${esc(segment.end_state)}</textarea></label>
    <div><button class="pill small blue">${planned ? "保存剧本" : "保存并从此段重拍"}</button><button class="pill small" type="button">取消</button></div>`;
  const save = $("button", form);
  const cancel = $("button[type=button]", form);
  card.replaceWith(form);
  $("textarea", form).focus();
  cancel.addEventListener("click", () => {
    form.replaceWith(card);
    loadRuns();
  });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    if (save.disabled) return;
    const fields = new FormData(form);
    save.disabled = cancel.disabled = true;
    try {
      await api("api/agent/edit_segment", { id, index, seconds: +fields.get("seconds"),
        action: fields.get("action"), end_state: fields.get("end_state") });
      form.replaceWith(card);
      pollDriveSync(true);
      toast(planned ? "已更新剧本，满意后点「🎬 确认开拍」" : "已提交，从此段重拍");
      loadRuns(true);
    } catch (err) {
      toast(err.message, true);
    } finally {
      save.disabled = cancel.disabled = false;
    }
  });
}

export function bindAgent({ refreshLibrary: refresh }) {
  refreshLibrary = refresh;
  $("#btnAgent").addEventListener("click", () => startAgent(false).catch(e => toast(e.message, true)));
  $("#btnAgentPlan")?.addEventListener("click", () => startAgent(true).catch(e => toast(e.message, true)));
  $("#agentSeconds").addEventListener("input", e => { $("#agentSecondsVal").textContent = e.target.value; savePrefs(); });
  $("#agentPanel").addEventListener("click", async e => {
    const run = e.target.closest(".run")?.dataset.id;
    const act = e.target.dataset.ract;
    if (!run || !act) return;
    if (act === "preview-seg") {
      const url = e.target.dataset.url;
      if (!url) return;
      const video = document.createElement("video");
      video.controls = video.autoplay = true;
      video.src = url;
      $("#previewMedia").replaceChildren(video);
      $("#previewDialog").showModal();
      return;
    }
    if (act === "confirm") {
      e.target.disabled = true;
      try {
        await api("api/agent/confirm", { id: run });
        pollDriveSync(true);
        toast("已确认剧本，开始逐段生成 🎬");
        loadRuns(true);
      } catch (err) {
        toast(err.message, true);
      } finally {
        e.target.disabled = false;
      }
      return;
    }
    if (act === "revise") {
      const input = e.target.closest(".run").querySelector(".revise input");
      if (!input.value.trim()) return toast("写一句想怎么改", true);
      api("api/agent/revise", { id: run, message: input.value.trim() }).then(() => { input.value = ""; pollDriveSync(true); toast("修改已提交"); loadRuns(true); })
        .catch(err => toast(err.message, true));
    }
    if (act === "retry") {
      e.target.disabled = true;
      try {
        const res = await api("api/agent/retry", { id: run, planner: $("#agentPlanner").value });
        pollDriveSync(true);
        const lastLog = (res.log || []).slice(-1)[0]?.[1] || "已重新提交短片任务";
        toast(lastLog);
        loadRuns(true);
      } catch (err) {
        toast(err.message, true);
      } finally {
        e.target.disabled = false;
      }
      return;
    }
    if (act === "edit-seg") {
      editSegment(run, +e.target.dataset.seg, e.target.closest(".aseg"));
      return;
    }
    if (act === "stop") api("api/agent/stop", { id: run }).then(() => toast("正在停止并中断当前渲染…")).catch(err => toast(err.message, true));
    if (act === "del") {
      if (pendingDeletes.has(run)) return;
      const fid = renderedRuns.get(run)?.folder;
      const folder = state.folders.find(f => f.id === fid);
      let deleteFolder = false;
      if (folder) {
        const count = state.library.filter(a => a.folder === fid).length;
        const choice = await chooseDialog({
          title: "删除短片剧本",
          message: `请选择如何处理素材文件夹「${folder.name}」。`,
          actions: [
            { value: "with_folder", label: count ? `🗑 删除剧本及素材文件夹（${count} 个视频）` : "🗑 删除剧本及空文件夹", cls: "danger" },
            { value: "only_run", label: "仅删剧本记录" },
            { value: "cancel", label: "取消" },
          ],
        });
        if (choice === null) return;
        deleteFolder = choice === "with_folder";
      }
      const panel = $("#agentPanel");
      const card = panel.querySelector(`.run[data-id="${CSS.escape(run)}"]`);
      if (!card) return;
      const next = card.nextElementSibling;
      pendingDeletes.add(run);
      card.remove();
      panel.dataset.html = "";
      try {
        await api("api/agent/delete", deleteFolder ? { id: run, delete_folder: true } : { id: run });
        pendingDeletes.delete(run);
        pollDriveSync(true);
        loadRuns();
      } catch (err) {
        pendingDeletes.delete(run);
        panel.querySelector(":scope > .hint")?.remove();
        panel.insertBefore(card, next?.parentElement === panel ? next : null);
        panel.dataset.html = "";
        loadRuns(true);
        toast(err.message, true);
        return;
      }
      if (deleteFolder) {
        try {
          await refreshLibrary();
        } catch (err) {
          toast(`已删除短片剧本和素材文件夹，刷新素材库失败：${err.message}`, true);
          return;
        }
      }
      toast(deleteFolder ? "已删除短片剧本和素材文件夹" : "已删除短片剧本");
    }
  });
  $("#agentPlanner").addEventListener("change", savePrefs);
}
