import { $, state, api, pollDriveSync, toast, esc, assetById, fmtEta, MENTION_RE, TASK_NAME, shortModelName, syncSegs, savePrefs } from "./state.js";

import { setTop, renderTray, renderSlots, renderHighlight, markStale, signature, doGenerate, cancelRewritePreview } from "./composer.js";

import { renderLibrary } from "./library.js";

import { checkRewriter, updateFastHint } from "./settings.js";

const STATUS = { rewriting: "改写中", queued: "排队中", running: "生成中", joining: "接回原片", done: "完成", error: "失败", cancelled: "已取消" };
const STAGE = {
  rewrite_wait: "排队等待提示词改写…", rewrite_comfy_wait: "已排队，等前序任务完成后本地改写…", rewrite: "后台改写提示词中…",
  queued: "排队等 ComfyUI 有空…", prepare: "准备素材、加载模型", draw: "一笔一笔画出来", low: "先画出低分辨率的动作与构图",
  high: "长出高分辨率的细节", decode: "解码画面与声音、存档", join: "把新片段接回原片",
};
const INTENSITY = { off: "文戏", low: "动作·低", mid: "动作·中", high: "动作·高" };

function viewUrl(v) { return `api/view?filename=${encodeURIComponent(v.filename)}&subfolder=${encodeURIComponent(v.subfolder || "")}&type=${encodeURIComponent(v.type || "output")}`; }

export function jobVideos(j) {
  const videos = [];
  if (j.full_video) videos.push({ tab: "full", label: "完整版", url: `outputs/${encodeURIComponent(j.full_video)}`, name: j.full_video });
  if (j.video) videos.push({ tab: "part", label: j.full_video ? "只看新片段" : "视频", url: viewUrl(j.video), name: j.video.filename });
  return videos;
}

function currentVideo(j, videos) {
  return videos.find(v => v.tab === state.videoTab[j.id]) || videos[0];
}

function jobDownload(j) {
  if (j.status !== "done") return "";
  const media = j.image ? { url: viewUrl(j.image), name: j.image.filename } : currentVideo(j, jobVideos(j));
  return media ? `<a class="pill small" href="${esc(media.url)}" download="${esc(media.name)}">⬇ 下载</a>` : "";
}

const videoPreloadObserver = typeof IntersectionObserver === "function"
  ? new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.preload = "metadata";
      videoPreloadObserver.unobserve(entry.target);
    }
  }, { rootMargin: "300px 0px" })
  : null;

function fmtElapsed(sec) {
  if (typeof sec !== "number" || !Number.isFinite(sec) || sec < 0) return "";
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60), s = Math.round(sec % 60);
  return s === 60 ? `${m + 1}分0秒` : `${m}分${s}秒`;
}

function progressInfo(j) {
  const p = j.progress || { stage: "queued", percent: 0 };
  const color = p.stage === "high" || j.status === "rewriting" ? "blue" : p.stage === "decode" || p.stage === "join" ? "green" : "";
  const label = STAGE[p.stage] || "生成中";
  const eta = `${p.percent}% · ${fmtEta(p.eta)}${p.live === false ? "（进度监看未连接，时间是估的）" : ""}`;
  return { percent: p.percent, color, label, eta };
}

function jobMedia(j) {
  if (j.mode === "image" && j.status === "done" && j.image) {
    return `<div class="media"><a href="${viewUrl(j.image)}" target="_blank"><img class="result" loading="lazy" src="${viewUrl(j.image)}" alt=""></a></div>`;
  }
  if (j.status === "done" && (j.video || j.full_video)) {
    const tabs = jobVideos(j);
    const cur = currentVideo(j, tabs);
    return `<div class="media"><video controls preload="none" src="${cur.url}"></video></div>` +
      (tabs.length > 1 ? `<div class="vtabs">${tabs.map(t => `<button data-tab="${t.tab}" class="${t.tab === cur.tab ? "active" : ""}">${t.label}</button>`).join("")}</div>` : "");
  }
  if (j.status === "error") {
    return `<div class="stage err"><img src="static/img/oops.png" alt=""><div class="slabel">哎呀，这次没做出来</div></div>`;
  }
  if (j.status === "cancelled" || j.status === "done") return "";
  return `<div class="stage run"><img src="static/img/mascot.png" alt="">
    <div class="slabel"></div>
    <div class="bar"><i style="width:0%"></i></div>
    <div class="eta"></div></div>`;
}

function updateCardProgress(card, j) {
  const stage = $(".stage.run", card);
  if (!stage) return;
  const info = progressInfo(j);
  $(".slabel", stage).textContent = info.label;
  const bar = $(".bar", stage);
  bar.className = `bar${info.color ? " " + info.color : ""}`;
  bar.firstElementChild.style.width = `${info.percent}%`;
  $(".eta", stage).textContent = info.eta;
}

const pendingDeletes = new Set();
let pollSequence = 0;
const activeJob = j => ["rewriting", "queued", "running", "joining"].includes(j.status);

export async function loadJobs() {
  const sequence = ++pollSequence;
  let jobs;
  try {
    jobs = await api("api/jobs");
  } catch {
    if (sequence === pollSequence) schedulePoll(true);
    return;
  }
  if (sequence !== pollSequence) return;
  jobs = jobs.filter(job => !pendingDeletes.has(job.id));
  const completed = new Set();
  for (const j of jobs) {
    const prev = state.seenStatus[j.id];
    if (prev && prev !== "done" && j.status === "done") completed.add(j.id);
    state.seenStatus[j.id] = j.status;
  }
  state.jobs = jobs;
  renderJobs();
  for (const card of $("#jobList").children) {
    if (!completed.has(card.dataset.id)) continue;
    const media = $(".media", card);
    if (!media) continue;
    media.insertAdjacentHTML("afterbegin", `<img class="cheer" src="static/img/cheer.png" alt="">`);
    const cheer = media.firstElementChild;
    setTimeout(() => cheer.remove(), 4000);
  }
  if (completed.size > 0) pollDriveSync(true);
  schedulePoll(jobs.some(activeJob));
}

function filterJobs() {
  const filter = $("#jobFilter").value;
  const jobs = new Map(state.jobs.map(job => [job.id, job]));
  for (const card of $("#jobList").children) {
    const job = jobs.get(card.dataset.id);
    if (!job) continue;
    card.hidden = filter === "active" ? !activeJob(job) :
      filter === "image" ? job.mode !== "image" : filter === "video" && job.mode === "image";
  }
}

function renderJobs() {
  const list = $("#jobList");
  const existing = new Map([...list.children].filter(card => card.classList.contains("job"))
    .map(card => [card.dataset.id, card]));
  const empty = list.querySelector(":scope > .hint");
  if (state.jobs.length && empty) empty.remove();
  const order = [];
  const lazyVideos = [];
  let doneVideos = 0;
  for (const j of state.jobs) {
    const isDoneVideo = j.status === "done" && j.mode !== "image" && Boolean(j.video || j.full_video);
    const eagerVideo = isDoneVideo && doneVideos < 3;
    if (isDoneVideo) doneVideos++;
    const skill = j.skill ? (state.config?.skills.find(s => s.id === j.skill)?.title || j.skill) : "";
    const model = j.unet ? shortModelName(j.unet) : "";
    const elapsed = fmtElapsed(j.elapsed);
    const h = `<div class="job" data-id="${j.id}">${jobMedia(j)}<div class="jbody">
      <div class="jmeta"><span class="st ${j.status}">${STATUS[j.status]}</span>
        <span class="task">${TASK_NAME[j.task] || "参考"}${j.extend ? "＋延伸" : ""}</span>
        <span>${j.width ? `${j.width}×${j.height}` : `${j.aspect} ${j.resolution}`}</span>
        ${j.mode === "image" ? `<span>${(j.refs || []).length} 张参考</span>` :
          `<span>${j.seconds}s</span><span>${INTENSITY[j.intensity] || j.intensity}</span>${skill ? `<span>${esc(skill)}</span>` : ""}`}
        ${model ? `<span class="model" title="${esc(j.unet)}">${esc(model)}</span>` : ""}
        ${j.steps ? `<span>${esc(j.steps)} 步</span>` : ""}
        ${elapsed ? `<span title="实际生成耗时">⏱ ${elapsed}</span>` : ""}
        ${j.seed != null ? `<span>seed ${j.seed}</span>` : ""}<span>${new Date(j.created * 1000).toLocaleString()}</span></div>
      <div class="jprompt" title="${esc(j.prompt)}">${esc(j.prompt)}</div>
      ${j.error ? `<div class="error">${esc(j.error)}</div>` : ""}${j.join_error ? `<div class="error">${esc(j.join_error)}</div>` : ""}
      <div class="jactions">
        ${["error", "cancelled"].includes(j.status) ? `<button class="pill small yellow" data-act="retry" title="按原参数重新提交并移除这条记录">↻ 重试</button>` : ""}
        <button class="pill small" data-act="reuse">加载设置</button>
        <button class="pill small" data-act="copy">复制提示词</button>
        ${jobDownload(j)}
        ${j.status === "done" && j.mode === "image" ? `<button class="pill small blue" data-act="tovideo" title="把这张图当首帧，直接生成视频">🎬 变成视频</button>` : ""}
        ${j.status === "done" ? `<button class="pill small mint" data-act="tolib">＋加入素材库</button>` : ""}
        ${["rewriting", "queued", "running"].includes(j.status) ? `<button class="pill small" data-act="cancel">⏹ 停止</button>` : ""}
        <button class="pill small" data-act="del" title="删除任务并同步删除对应的输出文件">删除</button>
      </div></div></div>`;
    const current = existing.get(j.id);
    existing.delete(j.id);
    if (current?.dataset.html === h) {
      if (activeJob(j)) updateCardProgress(current, j);
      order.push(current);
      continue;
    }
    const wrapper = document.createElement("div");
    wrapper.innerHTML = h;
    const card = wrapper.firstElementChild;
    card.dataset.html = h;
    if (activeJob(j)) updateCardProgress(card, j);
    if (current) current.replaceWith(card);
    const videoEl = $("video", card);
    if (videoEl) {
      if (eagerVideo) videoEl.preload = "metadata";
      else lazyVideos.push(videoEl);
    }
    order.push(card);
  }
  existing.forEach(card => {
    const v = $("video", card);
    if (v && videoPreloadObserver) videoPreloadObserver.unobserve(v);
    card.remove();
  });
  if (!order.length) {
    if (!empty) list.innerHTML = `<div class="hint">还没有作品，写一段描述按下「生成视频」吧！</div>`;
    return;
  }
  order.forEach((card, index) => {
    const atPosition = list.children[index];
    if (atPosition !== card) list.insertBefore(card, atPosition || null);
  });
  if (videoPreloadObserver) {
    for (const videoEl of lazyVideos) videoPreloadObserver.observe(videoEl);
  }
  filterJobs();
}
function schedulePoll(active) {
  clearTimeout(schedulePoll.timer);
  const delay = document.hidden ? (active ? 10000 : 30000) : (active ? 2000 : 20000);
  schedulePoll.timer = setTimeout(loadJobs, delay);
}

function reuseJob(job) {
  cancelRewritePreview();
  if (job.mode === "image") { state.imageSize = job.image_size || state.imageSize; setTop("image"); }
  else { state.videoMode = job.mode || "ref"; setTop("video"); }
  $("#prompt").value = job.prompt;
  state.tray = (job.tray || []).filter(t => assetById(t.id));
  state.first = job.first_id && assetById(job.first_id) ? job.first_id : null;
  state.last = job.last_id && assetById(job.last_id) ? job.last_id : null;
  state.aspect = job.aspect || state.aspect;
  state.resolution = job.resolution || state.resolution;
  state.intensity = job.intensity || state.intensity;
  if (job.seconds != null) {
    $("#seconds").value = job.seconds;
    $("#secondsVal").textContent = $("#seconds").value;
  }
  $("#skill").value = job.skill || "";
  $("#seed").value = job.seed;
  if (typeof job.fast === "boolean") {
    $("#fastMode").checked = job.fast;
    updateFastHint();
  }
  syncSegs();
  savePrefs();
  renderTray(); renderSlots(); renderLibrary();
  const finalPrompt = job.final_prompt || "";
  $("#rewriteText").value = finalPrompt;
  $("#rewriteMeta").textContent = "";
  $("#rewriteBox").hidden = !finalPrompt.trim();
  state.rewriteSig = finalPrompt.trim() ? signature() : null;
  markStale();
  toast(state.rewriteSig ? "已加载这次的设置（含最终提示词）" : "已加载这次的设置");
}

// 🖼 → 🎬: the picture becomes the first frame of an I2VA clip. The rewriter sees the picture, so the
// picture's own description is enough to start from; the current video settings (seconds, intensity) apply.
async function imageToVideo(job) {
  cancelRewritePreview();
  toast("把这张图放进素材库，当首帧…");
  const item = await api("api/library/from_job", { id: job.id, folder: state.folder });
  if (!assetById(item.id)) state.library.unshift(item);
  state.videoMode = "frames";
  setTop("video");
  state.first = item.id; state.last = null; state.aspect = "auto";
  syncSegs(); renderSlots();
  savePrefs();
  $("#prompt").value = "让这张图自然地动起来，延续画面里的情境：" + job.prompt.replace(MENTION_RE, "").trim();
  renderHighlight();
  // the rewrite switch is off in the picture tab (local provider); wait until it is restored for video,
  // otherwise this clip goes out with the raw Chinese description and H3 reads it aloud / burns subtitles
  await checkRewriter();
  await doGenerate(loadJobs);
}

async function deleteJob(job) {
  const index = state.jobs.indexOf(job);
  const followingIds = new Set(state.jobs.slice(index + 1).map(item => item.id));
  pendingDeletes.add(job.id);
  state.jobs.splice(index, 1);
  renderJobs();
  try {
    const res = await api("api/jobs/delete", { id: job.id });
    // A poll started before the delete completed may still contain this job.
    ++pollSequence;
    schedulePoll(true);
    pollDriveSync(true);
    if (res.failed_files?.length) toast(`记录已删除，部分文件删除失败：${res.failed_files.join("；")}`, true);
    else toast(res.deleted_files > 0 ? "已删除任务及对应文件" : "已删除任务记录");
  } catch (err) {
    const next = state.jobs.findIndex(item => followingIds.has(item.id));
    state.jobs.splice(next < 0 ? state.jobs.length : next, 0, job);
    renderJobs();
    throw err;
  } finally {
    pendingDeletes.delete(job.id);
  }
}

export function bindJobs() {
  $("#jobFilter").addEventListener("change", filterJobs);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) loadJobs();
  });
  $("#jobList").addEventListener("click", async e => {
    const card = e.target.closest(".job");
    const job = state.jobs.find(j => j.id === card?.dataset.id);
    if (!job) return;
    if (e.target.dataset.tab) { state.videoTab[job.id] = e.target.dataset.tab; renderJobs(); return; }
    const act = e.target.dataset.act;
    try {
      if (act === "reuse") reuseJob(job);
      if (act === "copy") { await navigator.clipboard.writeText(job.final_prompt || job.prompt); toast("已复制"); }
      if (act === "tolib") {
        toast("加入素材库中…");
        const item = await api("api/library/from_job", { id: job.id, folder: state.folder });
        state.library.unshift(item);
        renderLibrary();
        pollDriveSync(true);
        toast("已加入素材库，可以拿来延伸或当参考 🧵");
      }
      if (act === "tovideo") await imageToVideo(job);
      if (act === "retry") {
        e.target.disabled = true;
        try {
          const retried = await api("api/jobs/retry", { id: job.id });
          pollDriveSync(true);
          toast(retried.status === "rewriting" ? "已重新提交，后台改写提示词中 ✨" : "已重新加入队列 ↻");
          await loadJobs();
        } finally {
          e.target.disabled = false;
        }
      }
      if (act === "cancel") {
        e.target.disabled = true;
        try {
          await api("api/jobs/cancel", { id: job.id });
          pollDriveSync(true);
          toast("任务已取消");
          await loadJobs();
        } finally {
          e.target.disabled = false;
        }
      }
      if (act === "del") {
        await deleteJob(job);
      }
    } catch (err) { toast(err.message, true); }
  });
}
