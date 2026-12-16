"use strict";

const $ = (s, el = document) => el.querySelector(s);
const KIND_LABEL = { image: "图片", video: "视频", audio: "音频" };
const KIND_ICON = { image: "🖼", video: "🎬", audio: "🎵" };
const MENTION_RE = /@(圖片|图片|Image|影片|视频|Video|音訊|音频|Audio)\s?(\d+)/gi;
const MENTION_KIND = { "圖片": "image", "图片": "image", image: "image", "影片": "video", "视频": "video", video: "video", "音訊": "audio", "音频": "audio", audio: "audio" };
const PLACEHOLDER = {
  ref: "描述你想要的视频，输入 @ 选择参考素材。\n例：@图片1 的少女在月夜花田举起大镰刀，转身轻声说：「今晚的月色，很适合收割。」\n要接续一段视频：把它加进参考、切成「延伸」，再写接下来发生什么。",
  frames: "描述从首帧走到尾帧之间发生什么（只放一张也可以）。\n例：她放下手上的书，起身走到窗边拉开窗帘，阳光洒进整个房间。",
  text: "用文字描述整段视频：画面、动作、对白、声音。\n例：深夜的便利商店，店员一边打哈欠一边补货，门铃突然响起，一只淋湿的橘猫走了进来。",
  agent: "一句话说你想要的短片，参考图会自动分配到每一段。\n例：@图片1 的少女在月下花田遇见一只迷路的小狐狸，最后抱着它一起回家。\n做好之后，可以在下面用一句话修改（例：第二段改成下雨），只会重做受影响的段落。",
  image: "描述你想要的画面；有参考图就用 @ 标记它们。\n例：@图片1 的女孩穿着 @图片2 的外套，站在雨夜的霓虹街口，回头看镜头。\n画好之后按「🎬 变成视频」，这张图就会直接当首帧动起来。",
};
const TASK_NAME = { Ref2VA: "参考", T2VA: "纯文字", I2VA: "首帧", FL2VA: "首尾帧", L2VA: "尾帧", T2I: "文生图", Edit: "参考生图" };
const REF_HINT = {
  ref: "在素材库按「＋参考」加入，再用 <b>@</b> 标记；视频可以切成「延伸」",
  image: "最多 9 张参考图，用 <b>@</b> 标记；不标记就照顺序全部使用",
  agent: "角色、场景的参考图（照顺序叫 图片1、图片2…），规划模型会决定每一段用哪几张",
};
// tray-using modes that only take pictures
const PICTURE_TRAY = new Set(["image", "agent"]);

const state = {
  library: [], folders: [], folder: null, tray: [], libKind: "all", mode: "ref", first: null, last: null,
  aspect: "auto", resolution: "720P", intensity: "off", imageSize: "1.3K", top: "video", videoMode: "ref",
  config: null, unetInfo: new Map(), rewriteSig: null, busy: false, jobs: [], seenStatus: {}, videoTab: {},
};

const PREF_KEY = "h3toybox.prefs.v1";
const PREF_SEGS = { aspect: "#aspectSeg", resolution: "#resSeg", intensity: "#intensitySeg", imageSize: "#imgSizeSeg" };
const PREF_RANGES = ["seconds", "agentSeconds"];

function loadPrefs() {
  let prefs;
  try {
    prefs = JSON.parse(localStorage.getItem(PREF_KEY));
  } catch {
    return;
  }
  if (!prefs || typeof prefs !== "object") return;

  for (const [key, id] of Object.entries(PREF_SEGS)) {
    if ([...$(id).children].some(b => b.dataset.v === prefs[key])) state[key] = prefs[key];
  }
  if ([...$("#topTabs").children].some(b => b.dataset.top === prefs.top && !b.disabled)) state.top = prefs.top;
  if ([...$("#modeTabs").children].some(b => b.dataset.mode === prefs.videoMode)) state.videoMode = prefs.videoMode;
  for (const key of PREF_RANGES) {
    const input = $(`#${key}`);
    const value = prefs[key];
    if (Number.isInteger(value) && value >= +input.min && value <= +input.max && (value - +input.min) % +input.step === 0) {
      input.value = value;
      $(`#${key}Val`).textContent = input.value;
    }
  }
  if (typeof prefs.fastMode === "boolean") $("#fastMode").checked = prefs.fastMode;
  if ([...$("#agentPlanner").options].some(o => o.value === prefs.agentPlanner)) $("#agentPlanner").value = prefs.agentPlanner;
}

function savePrefs() {
  const { aspect, resolution, intensity, imageSize, top, videoMode } = state;
  try {
    localStorage.setItem(PREF_KEY, JSON.stringify({
      aspect, resolution, intensity, imageSize, top, videoMode,
      seconds: +$("#seconds").value, agentSeconds: +$("#agentSeconds").value,
      fastMode: $("#fastMode").checked, agentPlanner: $("#agentPlanner").value,
    }));
  } catch {
    // Storage can be disabled by the browser.
  }
}

// ------------------------------------------------------------ api
async function api(path, body, raw) {
  const opt = body === undefined ? {} : raw ? { method: "POST", body, headers: raw } :
    { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } };
  const r = await fetch(path, opt);
  const data = await r.json();
  if (!r.ok || data.error) throw new Error(data.error || r.statusText);
  return data;
}

function toast(msg, isError) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), isError ? 7000 : 2800);
}

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const assetById = id => state.library.find(a => a.id === id);
const thumbStyle = a => a.thumb ? `style="background-image:url('library/${a.thumb}')"` : "";

function fmtEta(sec) {
  if (sec == null) return "";
  if (sec < 6) return "快好了！";
  const m = Math.floor(sec / 60), s = Math.round(sec % 60);
  return "还要约 " + (m ? `${m} 分 ` : "") + `${s} 秒`;
}

// ------------------------------------------------------------ library
async function loadLibrary() {
  [state.library, state.folders] = await Promise.all([api("api/library"), api("api/folders")]);
  if (state.folder && !state.folders.some(f => f.id === state.folder)) state.folder = null;
  state.tray = state.tray.filter(t => assetById(t.id));
  if (state.first && !assetById(state.first)) state.first = null;
  if (state.last && !assetById(state.last)) state.last = null;
  renderLibrary();
  renderTray();
  renderSlots();
}

function cardActions(a) {
  const inTray = state.tray.some(t => t.id === a.id);
  const btns = [];
  if (state.mode === "ref" || (PICTURE_TRAY.has(state.mode) && a.kind === "image"))
    btns.push(`<button class="pill small yellow" data-act="add">${inTray ? "已加入 ✓" : "＋参考"}</button>`);
  if (state.mode === "frames" && a.kind === "image") {
    btns.push(`<button class="pill small mint" data-act="first">设为首帧</button>`);
    btns.push(`<button class="pill small mint" data-act="last">设为尾帧</button>`);
  }
  btns.push(`<button class="pill small" data-act="del">删除</button>`);
  return btns.join("");
}

// Folders only exist at the top level. Assets without a folder (or whose folder was deleted) live at the top.
const folderOf = a => (a.folder && state.folders.some(f => f.id === a.folder) ? a.folder : null);

function renderCrumbs() {
  const cur = state.folders.find(f => f.id === state.folder);
  $("#crumbs").innerHTML = `<span class="crumb ${cur ? "" : "cur"}" data-crumb="root" title="把素材拖到这里可以移出文件夹">🧸 全部素材</span>` +
    (cur ? ` › <span class="crumb cur">📁 ${esc(cur.name)}</span>` : "");
}

function renderLibrary() {
  renderCrumbs();
  const items = state.library.filter(a => folderOf(a) === state.folder && (state.libKind === "all" || a.kind === state.libKind));
  const folders = state.folder ? [] : state.folders.map(f => {
    const inside = state.library.filter(a => folderOf(a) === f.id);
    const thumbs = inside.filter(a => a.thumb).slice(0, 4);
    return `<div class="folder" data-folder="${f.id}" title="点开文件夹；把素材拖到这里就会放进去">
      <span class="fcount">${inside.length}</span>
      <div class="ficon ${thumbs.length ? "" : "empty"}">${thumbs.length ? thumbs.map(a => `<i style="background-image:url('library/${a.thumb}')"></i>`).join("") : "📁"}</div>
      <div class="fname">📁 ${esc(f.name)}</div>
      <div class="card-actions"><button class="pill small yellow" data-fact="open">打开</button>
        <button class="pill small" data-fact="rename">改名</button><button class="pill small" data-fact="delete">删除</button></div></div>`;
  });
  const cards = items.map(a => {
    const inTray = (state.mode === "ref" || PICTURE_TRAY.has(state.mode)) && state.tray.some(t => t.id === a.id);
    const slot = state.mode === "frames" ? (a.id === state.first ? "首帧" : a.id === state.last ? "尾帧" : "") : "";
    const extra = a.kind === "video" ? ` · ${a.duration}s${a.has_audio ? " · 有声" : ""}` : "";
    return `<div class="card ${inTray || slot ? "in-tray" : ""}" data-id="${a.id}" draggable="true">
      <span class="kind ${a.kind}">${KIND_LABEL[a.kind]}</span>${slot ? `<span class="badge-on">${slot}</span>` : ""}
      <div class="thumb" ${thumbStyle(a)}>${a.thumb ? "" : KIND_ICON[a.kind]}</div>
      <div class="meta" title="${esc(a.name)}">${esc(a.name)}${extra}</div>
      <div class="card-actions">${cardActions(a)}</div></div>`;
  });
  $("#libGrid").innerHTML = folders.concat(cards).join("") ||
    `<div class="hint">${state.folder ? "文件夹是空的：把素材拖到上面的「🧸 全部素材」以外的文件夹，或在这里直接上传" : "素材库是空的，先上传一些素材吧"}</div>`;
}

async function moveAssets(ids, folder) {
  state.library = await api("api/library/move", { ids, folder });
  renderLibrary();
  const f = state.folders.find(x => x.id === folder);
  toast(f ? `放进「${f.name}」了 📁` : "移到全部素材了");
}

async function folderAction(body) {
  state.folders = await api("api/folders", body);
  if (body.action === "delete") state.library = await api("api/library");
  renderLibrary();
}

async function uploadFiles(files) {
  if (!files.length) return;
  let success = 0, failed = 0;
  let lastError = "";
  for (const f of files) {
    try {
      toast(`上传中：${f.name}`);
      const item = await api("api/upload", f, { "X-Filename": encodeURIComponent(f.name), "X-Folder": state.folder || "",
        "Content-Type": "application/octet-stream" });
      state.library.unshift(item);
      success += 1;
    } catch (e) {
      failed += 1;
      lastError = `${f.name}：${e.message}`;
    }
  }
  renderLibrary();
  if (!success) toast(`上传失败：${failed} 个\n${lastError}`, true);
  else if (failed) toast(`已上传 ${success} 个，${failed} 个失败`, true);
  else toast(`上传完成：${success} 个 ✨`);
}

// ------------------------------------------------------------ tray + labels (ref mode)
function trayLabels() {
  const counters = { image: 0, video: 0, audio: 0 };
  return state.tray.map(t => {
    const a = assetById(t.id);
    if (t.extend) return { ...t, asset: a, label: null };
    counters[a.kind] += 1;
    return { ...t, asset: a, label: KIND_LABEL[a.kind] + counters[a.kind] };
  });
}

function renderTray() {
  const items = trayLabels();
  $("#tray").innerHTML = items.length ? items.map((t, i) => {
    const a = t.asset;
    const opts = [];
    if (a.kind === "video") {
      if (!t.extend && a.has_audio) opts.push(`<label><input type="checkbox" data-act="vaudio" ${t.use_audio !== false ? "checked" : ""}>用视频声音</label>`);
      opts.push(`<label><input type="checkbox" data-act="extend" ${t.extend ? "checked" : ""}>🧵 延伸这段视频</label>`);
    }
    return `<div class="chip ${a.kind} ${t.extend ? "extend" : ""}" data-i="${i}">
      <div class="cthumb" ${thumbStyle(a)}>${a.thumb ? "" : KIND_ICON[a.kind]}</div>
      <div><div class="clabel">${t.extend ? "🧵 延伸来源" : "@" + t.label}</div>
        <div class="cname" title="${esc(a.name)}">${esc(a.name)}</div>
        ${opts.length ? `<div class="opts">${opts.join("")}</div>` : ""}</div>
      ${t.extend ? "" : `<button class="x" data-act="insert" title="插入标记">@</button>`}
      <button class="x" data-act="remove" title="移除">✕</button>
    </div>`;
  }).join("") : `<div class="tray-empty">还没有参考素材～从左边的素材库按「＋参考」</div>`;
  $("#extendNote").hidden = !state.tray.some(t => t.extend);
  renderHighlight();
  markStale();
}

function addToTray(id) {
  if (state.tray.some(t => t.id === id)) return;
  const kind = assetById(id).kind;
  if (PICTURE_TRAY.has(state.mode) && kind !== "image") return toast("这里只能用图片当参考", true);
  const limits = { image: 9, video: 3, audio: 3 };
  if (state.tray.filter(t => assetById(t.id).kind === kind && !t.extend).length >= limits[kind])
    return toast(`${KIND_LABEL[kind]}最多 ${limits[kind]} 个`, true);
  state.tray.push({ id, use_audio: true, extend: false });
  renderTray();
  renderLibrary();
}

// Changing which tray items are numbered (remove / mark as extension) renumbers @mentions
// so the remaining references keep pointing at the same assets.
function relabel(mutate, removedName) {
  const before = trayLabels();
  mutate();
  const after = Object.fromEntries(trayLabels().filter(t => t.label).map(t => [t.id, t.label]));
  const map = Object.fromEntries(before.filter(t => t.label).map(t => [t.label, after[t.id] || null]));
  const ta = $("#prompt");
  ta.value = ta.value.replace(MENTION_RE, (m, k, n) => {
    const kind = MENTION_KIND[k.toLowerCase()] || MENTION_KIND[k];
    const key = KIND_LABEL[kind] + n;
    if (!(key in map)) return m;
    return map[key] ? "@" + map[key] : `「${removedName(key)}」`;
  });
  renderTray();
  renderLibrary();
}

function removeFromTray(index) {
  const removed = trayLabels()[index];
  relabel(() => state.tray.splice(index, 1), () => removed.asset.name);
}

function setExtend(index, on) {
  const target = state.tray[index];
  const name = assetById(target.id).name;
  relabel(() => {
    for (const t of state.tray) t.extend = false;
    target.extend = on;
  }, () => name + "（延伸来源）");
}

// ------------------------------------------------------------ frame slots
function renderSlots() {
  for (const slot of ["first", "last"]) {
    const el = $(`.slot[data-slot=${slot}]`);
    const a = state[slot] && assetById(state[slot]);
    el.classList.toggle("filled", !!a);
    $(".slot-body", el).innerHTML = a
      ? `<img src="library/${a.thumb}" alt=""><button class="pill small x" data-clear="${slot}">✕</button>`
      : `在素材库的图片上按「设为${slot === "first" ? "首帧" : "尾帧"}」`;
  }
  renderLibrary();
  markStale();
}

// ------------------------------------------------------------ modes
function setTop(top) {
  state.top = top;
  for (const b of $("#topTabs").children) b.classList.toggle("active", b.dataset.top === top);
  setMode(top === "video" ? state.videoMode : top);
  if (top === "agent") loadRuns();
}

function setMode(mode) {
  state.mode = mode;
  closeMenu();
  if (!PICTURE_TRAY.has(mode)) state.videoMode = mode;
  const isImage = mode === "image", isAgent = mode === "agent";
  const group = isImage ? "image" : isAgent ? "agent" : "video";
  for (const b of $("#modeTabs").children) b.classList.toggle("active", b.dataset.mode === mode);
  $("#modeTabs").hidden = group !== "video";
  for (const el of document.querySelectorAll(".opt[data-only]")) el.hidden = !el.dataset.only.split(" ").includes(group);
  $("#refArea").hidden = !(mode === "ref" || PICTURE_TRAY.has(mode));
  $("#refHint").innerHTML = REF_HINT[PICTURE_TRAY.has(mode) ? mode : "ref"];
  $("#rewriteRow").hidden = isAgent;
  $("#agentRow").hidden = !isAgent;
  $("#agentPanel").hidden = !isAgent;
  $("#rewriteBox").hidden = isAgent || !$("#rewriteText").value;
  $("#framesArea").hidden = mode !== "frames";
  if (!state.busy) $("#btnGenerate").textContent = isImage ? "🖼 生成图片" : "🎬 生成视频";
  if (state.config) checkRewriter();
  $("#prompt").placeholder = PLACEHOLDER[mode];
  $("#extendNote").hidden = !(mode === "ref" && state.tray.some(t => t.extend));
  renderLibrary();
  renderHighlight();
  markStale();
}

// ------------------------------------------------------------ editor: highlight + @ menu
function renderHighlight() {
  const ta = $("#prompt");
  const valid = new Set(trayLabels().filter(t => t.label).map(t => t.label));
  let html = "";
  let last = 0;
  if (state.mode === "ref" || PICTURE_TRAY.has(state.mode)) {
    for (const m of ta.value.matchAll(MENTION_RE)) {
      const kind = MENTION_KIND[m[1].toLowerCase()] || MENTION_KIND[m[1]];
      const ok = valid.has(KIND_LABEL[kind] + m[2]);
      html += esc(ta.value.slice(last, m.index)) + `<mark class="${ok ? "m-" + kind : "m-bad"}">${esc(m[0])}</mark>`;
      last = m.index + m[0].length;
    }
  }
  $("#editorBackdrop").innerHTML = html + esc(ta.value.slice(last)) + "\n";
  $("#editorBackdrop").scrollTop = ta.scrollTop;
}

function caretCoords(ta) {
  const mirror = document.createElement("div");
  const cs = getComputedStyle(ta);
  for (const p of ["fontFamily", "fontSize", "lineHeight", "padding", "border", "width", "whiteSpace", "wordWrap", "letterSpacing", "boxSizing"])
    mirror.style[p] = cs[p];
  Object.assign(mirror.style, { position: "absolute", visibility: "hidden", top: 0, left: 0 });
  mirror.textContent = ta.value.slice(0, ta.selectionStart);
  const marker = document.createElement("span");
  marker.textContent = "​";
  mirror.appendChild(marker);
  ta.parentElement.appendChild(mirror);
  const pos = { top: marker.offsetTop - ta.scrollTop + parseFloat(cs.lineHeight), left: marker.offsetLeft };
  mirror.remove();
  return pos;
}

const menu = { open: false, items: [], index: 0, start: 0 };

function updateMentionMenu() {
  if (state.mode !== "ref" && !PICTURE_TRAY.has(state.mode)) return closeMenu();
  const ta = $("#prompt");
  const upto = ta.value.slice(0, ta.selectionStart);
  const m = upto.match(/@([^\s@]{0,12})$/);
  if (!m) return closeMenu();
  const q = m[1].toLowerCase();
  menu.items = trayLabels().filter(t => t.label && (!q || t.label.toLowerCase().includes(q) || t.asset.name.toLowerCase().includes(q)));
  menu.start = ta.selectionStart - m[0].length;
  menu.index = Math.min(menu.index, Math.max(0, menu.items.length - 1));
  const el = $("#mentionMenu");
  el.innerHTML = menu.items.length ? menu.items.map((t, i) => `
    <div class="mi ${i === menu.index ? "active" : ""}" data-i="${i}">
      <div class="cthumb" ${thumbStyle(t.asset)}>${t.asset.thumb ? "" : KIND_ICON[t.asset.kind]}</div>
      <div><b>@${t.label}</b><div class="hint">${esc(t.asset.name)}</div></div></div>`).join("")
    : `<div class="empty">${state.tray.length ? "没有符合的素材" : "请先从素材库「＋参考」加入素材"}</div>`;
  const pos = caretCoords(ta);
  Object.assign(el.style, { top: pos.top + "px", left: Math.max(0, Math.min(pos.left, ta.clientWidth - 240)) + "px" });
  el.hidden = false;
  menu.open = true;
}

function closeMenu() { $("#mentionMenu").hidden = true; menu.open = false; menu.index = 0; }

function insertMention(label, replaceFrom) {
  const ta = $("#prompt");
  const from = replaceFrom ?? ta.selectionStart;
  const text = `@${label} `;
  ta.value = ta.value.slice(0, from) + text + ta.value.slice(ta.selectionStart);
  ta.selectionStart = ta.selectionEnd = from + text.length;
  ta.focus();
  closeMenu();
  renderHighlight();
  markStale();
}

// ------------------------------------------------------------ rewrite + generate
function requestBody() {
  return {
    mode: state.mode, prompt: $("#prompt").value, tray: state.mode === "ref" || state.mode === "image" ? state.tray : [],
    image_size: state.imageSize,
    first_id: state.mode === "frames" ? state.first : null, last_id: state.mode === "frames" ? state.last : null,
    seconds: +$("#seconds").value, aspect: state.aspect, resolution: state.resolution, intensity: state.intensity,
    skill: $("#skill").value, seed: $("#seed").value === "" ? null : +$("#seed").value, fast: $("#fastMode").checked,
  };
}
const signature = () => { const b = requestBody(); return JSON.stringify([b.mode, b.prompt, b.tray, b.first_id, b.last_id, b.mode === "image" ? 0 : b.seconds, b.skill]); };

function markStale() {
  if ($("#rewriteBox").hidden) return;
  $("#rewriteStale").hidden = state.rewriteSig === signature();
}

function setBusy(busy, label) {
  state.busy = busy;
  $("#btnGenerate").disabled = busy;
  $("#btnRewrite").disabled = busy || $("#useRewrite").disabled;
  $("#btnAgent").disabled = busy;
  $("#btnGenerate").textContent = busy ? label : state.mode === "image" ? "🖼 生成图片" : "🎬 生成视频";
}

function validate() {
  const body = requestBody();
  if (!body.prompt.trim()) throw new Error("请先写一段描述喔");
  if (body.mode === "frames" && !body.first_id && !body.last_id) throw new Error("首尾帧模式至少要放一张首帧或尾帧");
  if (body.mode === "ref" || body.mode === "image") {
    const valid = new Set(trayLabels().filter(t => t.label).map(t => t.label));
    for (const m of body.prompt.matchAll(MENTION_RE)) {
      const kind = MENTION_KIND[m[1].toLowerCase()] || MENTION_KIND[m[1]];
      if (!valid.has(KIND_LABEL[kind] + m[2])) throw new Error(`${m[0]} 没有对应的参考素材`);
    }
  }
  return body;
}

function rewriteTimer(on) {
  const box = $("#rewriteProgress");
  clearInterval(rewriteTimer.t);
  if (!on) { box.hidden = true; return; }
  const expect = Math.max(8, state.config?.rewrite_seconds || 25);
  const t0 = Date.now();
  box.hidden = false;
  const tick = () => {
    const el = (Date.now() - t0) / 1000;
    const pct = Math.min(95, 100 * (1 - Math.exp(-el / expect * 1.6)));
    $(".bar i", box).style.width = pct + "%";
    $("span", box).textContent = `✨ 改写中… ${fmtEta(Math.max(0, expect - el))}`;
  };
  tick();
  rewriteTimer.t = setInterval(tick, 500);
}

async function doRewrite() {
  const body = validate();
  const sig = signature();
  setBusy(true, "改写中…");
  $("#btnRewrite").textContent = "改写中…";
  rewriteTimer(true);
  try {
    const r = await api("api/rewrite", body);
    $("#rewriteText").value = r.prompt;
    $("#rewriteMeta").textContent = `· ${TASK_NAME[r.task] || r.task} · ${r.seconds_used} 秒`;
    $("#rewriteBox").hidden = false;
    state.rewriteSig = sig;
    if (state.config) state.config.rewrite_seconds = r.seconds_used;
    markStale();
    return r.prompt;
  } finally {
    rewriteTimer(false);
    setBusy(false);
    $("#btnRewrite").textContent = "改写预览";
  }
}

async function doGenerate() {
  if (state.busy) return;
  try {
    const body = validate();
    if ($("#useRewrite").checked) {
      body.final_prompt = state.rewriteSig === signature() && $("#rewriteText").value.trim()
        ? $("#rewriteText").value : await doRewrite();
    }
    setBusy(true, "送出中…");
    await api("api/generate", body);
    toast("丢进玩具箱了！🎁");
    await loadJobs();
  } catch (e) {
    toast(e.message, true);
  } finally {
    setBusy(false);
  }
}

// ------------------------------------------------------------ jobs
const STATUS = { queued: "排队中", running: "生成中", joining: "接回原片", done: "完成", error: "失败", cancelled: "已取消" };
const STAGE = {
  queued: "排队等 ComfyUI 有空…", prepare: "准备素材、加载模型", draw: "一笔一笔画出来", low: "先画出低分辨率的动作与构图",
  high: "长出高分辨率的细节", decode: "解码画面与声音、存档", join: "把新片段接回原片",
};
const INTENSITY = { off: "文戏", low: "动作·低", mid: "动作·中", high: "动作·高" };

function viewUrl(v) { return `api/view?filename=${encodeURIComponent(v.filename)}&subfolder=${encodeURIComponent(v.subfolder || "")}&type=${encodeURIComponent(v.type || "output")}`; }

function jobVideos(j) {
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

function jobMedia(j) {
  if (j.mode === "image" && j.status === "done" && j.image) {
    const cheer = state.cheer?.has(j.id) ? `<img class="cheer" src="static/img/cheer.png" alt="">` : "";
    return `<div class="media">${cheer}<a href="${viewUrl(j.image)}" target="_blank"><img class="result" src="${viewUrl(j.image)}" alt=""></a></div>`;
  }
  if (j.status === "done" && (j.video || j.full_video)) {
    const tabs = jobVideos(j);
    const cur = currentVideo(j, tabs);
    const cheer = state.cheer?.has(j.id) ? `<img class="cheer" src="static/img/cheer.png" alt="">` : "";
    return `<div class="media">${cheer}<video controls preload="metadata" src="${cur.url}"></video></div>` +
      (tabs.length > 1 ? `<div class="vtabs">${tabs.map(t => `<button data-tab="${t.tab}" class="${t.tab === cur.tab ? "active" : ""}">${t.label}</button>`).join("")}</div>` : "");
  }
  if (j.status === "error") {
    return `<div class="stage err"><img src="static/img/oops.png" alt=""><div class="slabel">哎呀，这次没做出来</div></div>`;
  }
  if (j.status === "cancelled" || j.status === "done") return "";
  const p = j.progress || { stage: "queued", percent: 0 };
  const color = p.stage === "high" ? "blue" : p.stage === "decode" || p.stage === "join" ? "green" : "";
  return `<div class="stage run"><img src="static/img/mascot.png" alt="">
    <div class="slabel">${STAGE[p.stage] || "生成中"}</div>
    <div class="bar ${color}"><i style="width:${p.percent}%"></i></div>
    <div class="eta">${p.percent}% · ${fmtEta(p.eta)}${p.live === false ? "（进度监看未连接，时间是估的）" : ""}</div></div>`;
}

async function loadJobs() {
  let jobs = [];
  try { jobs = await api("api/jobs"); } catch (e) { return schedulePoll(true); }
  state.cheer = state.cheer || new Set();
  for (const j of jobs) {
    const prev = state.seenStatus[j.id];
    if (prev && prev !== "done" && j.status === "done") {
      state.cheer.add(j.id);
      setTimeout(() => { state.cheer.delete(j.id); renderJobs(); }, 4000);
    }
    state.seenStatus[j.id] = j.status;
  }
  state.jobs = jobs;
  renderJobs();
  schedulePoll(jobs.some(j => ["queued", "running", "joining"].includes(j.status)));
}

function renderJobs() {
  const list = $("#jobList");
  // keep playing videos untouched: only re-render cards whose content changed
  const html = state.jobs.map(j => {
    const skill = j.skill ? (state.config?.skills.find(s => s.id === j.skill)?.title || j.skill) : "";
    const model = j.unet ? shortModelName(j.unet) : "";
    return `<div class="job" data-id="${j.id}">${jobMedia(j)}<div class="jbody">
      <div class="jmeta"><span class="st ${j.status}">${STATUS[j.status]}</span>
        <span class="task">${TASK_NAME[j.task] || "参考"}${j.extend ? "＋延伸" : ""}</span>
        <span>${j.width ? `${j.width}×${j.height}` : `${j.aspect} ${j.resolution}`}</span>
        ${j.mode === "image" ? `<span>${(j.refs || []).length} 张参考</span>` :
          `<span>${j.seconds}s</span><span>${INTENSITY[j.intensity] || j.intensity}</span>${skill ? `<span>${esc(skill)}</span>` : ""}`}
        ${model ? `<span class="model" title="${esc(j.unet)}">${esc(model)}</span>` : ""}
        ${j.steps ? `<span>${esc(j.steps)} 步</span>` : ""}
        <span>seed ${j.seed}</span><span>${new Date(j.created * 1000).toLocaleString()}</span></div>
      <div class="jprompt" title="${esc(j.prompt)}">${esc(j.prompt)}</div>
      ${j.error ? `<div class="error">${esc(j.error)}</div>` : ""}${j.join_error ? `<div class="error">${esc(j.join_error)}</div>` : ""}
      <div class="jactions">
        <button class="pill small" data-act="reuse">加载设置</button>
        <button class="pill small" data-act="copy">复制提示词</button>
        ${jobDownload(j)}
        ${j.status === "done" && j.mode === "image" ? `<button class="pill small blue" data-act="tovideo" title="把这张图当首帧，直接生成视频">🎬 变成视频</button>` : ""}
        ${j.status === "done" ? `<button class="pill small mint" data-act="tolib">＋加入素材库</button>` : ""}
        ${["queued", "running"].includes(j.status) ? `<button class="pill small" data-act="cancel">⏹ 停止</button>` : ""}
        <button class="pill small" data-act="del" title="删除任务并同步删除对应的输出文件">删除</button>
      </div></div></div>`;
  });
  const cards = [...list.children].filter(c => c.classList.contains("job"));
  const same = cards.length === html.length && cards.every((c, i) => c.dataset.id === state.jobs[i].id);
  if (!same) {
    list.innerHTML = html.join("") || `<div class="hint">还没有作品，写一段描述按下「生成视频」吧！</div>`;
    [...list.children].forEach((c, i) => { if (html[i]) c.dataset.html = html[i]; });
    return;
  }
  html.forEach((h, i) => {
    if (cards[i].dataset.html !== h) {
      const tmp = document.createElement("div");
      tmp.innerHTML = h;
      tmp.firstElementChild.dataset.html = h;
      cards[i].replaceWith(tmp.firstElementChild);
    }
  });
}

function schedulePoll(active) {
  clearTimeout(schedulePoll.timer);
  schedulePoll.timer = setTimeout(loadJobs, active ? 2000 : 20000);
}

function reuseJob(job) {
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
  syncSegs();
  savePrefs();
  renderTray(); renderSlots(); renderLibrary();
  $("#rewriteText").value = job.final_prompt;
  $("#rewriteBox").hidden = false;
  state.rewriteSig = signature();
  markStale();
  toast("已加载这次的设置（含最终提示词）");
}

// 🖼 → 🎬: the picture becomes the first frame of an I2VA clip. The rewriter sees the picture, so the
// picture's own description is enough to start from; the current video settings (seconds, intensity) apply.
async function imageToVideo(job) {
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
  await doGenerate();
}

// ------------------------------------------------------------ 🤖 短片 Agent
const RUN_STATUS = { queued: "排队中", planning: "规划中", generating: "生成中", done: "完成", error: "失败" };
const SEG_STATUS = { waiting: "等待", rewriting: "改写提示词", generating: "生成中", done: "完成" };

async function startAgent() {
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

async function loadRuns(force = false) {
  clearTimeout(loadRuns.t);
  const seq = (loadRuns.seq = (loadRuns.seq || 0) + 1);
  if (state.top !== "agent") return;
  let runs = [];
  try { runs = await api("api/agent/runs"); } catch (e) { return; }
  if (seq !== loadRuns.seq || state.top !== "agent") return;
  const panel = $("#agentPanel");
  const html = runs.slice(0, 10).map(runCard).join("") || `<div class="hint">还没有短片。放几张参考图、写一句话，按「🤖 开始做短片」。</div>`;
  // keep a typed revision and a playing video intact: only redraw when something changed
  const el = document.activeElement;
  const typing = !force && panel.contains(el) && el.tagName === "INPUT" && el.value;
  const playing = !force && [...panel.querySelectorAll("video")].some(v => !v.paused);
  if (panel.dataset.html !== html && !typing && !playing) { panel.innerHTML = html; panel.dataset.html = html; }
  const active = runs.some(r => ["queued", "planning", "generating"].includes(r.status));
  loadRuns.t = setTimeout(loadRuns, active ? 3000 : 15000);
}

// ------------------------------------------------------------ settings
async function loadConfig() {
  state.config = await api("api/config");
  const model = state.config.config.unet || "";
  $("#activeModel span").textContent = shortModelName(model) || "主模型";
  $("#activeModel").title = model;
  $("#activeModel").disabled = !model;
  updateFastHint();
  $("#skill").innerHTML = `<option value="">不使用</option>` +
    state.config.skills.map(s => `<option value="${s.id}">${esc(s.title)}</option>`).join("");
  $("#aspectSeg").innerHTML = `<button data-v="auto" title="首尾帧跟着首帧、延伸跟着原片；生图跟着第一张参考图">自动</button>` +
    state.config.aspects.map(a => `<button data-v="${a}">${a}</button>`).join("");
  $("#imgSizeSeg").innerHTML = (state.config.image_sizes || []).map(v => `<button data-v="${v}">${v}</button>`).join("");
  syncSegs();
  checkRewriter();
}

// The rewriter is optional (Colab can skip its 7 GB download): without it, the switch turns off.
async function checkRewriter() {
  const rw = state.config.config.rewriter;
  const mode = state.mode;
  const remote = rw.provider && rw.provider !== "local";
  // pictures are rewritten with Qwen's own spec, which only remote providers run (the local 9B is H3-only)
  const imageLocal = mode === "image" && !remote;
  let installed;
  if (!remote) {
    let models;
    try { models = await api("api/models"); } catch (e) { if (!imageLocal) return; }
    if (state.config.config.rewriter !== rw || state.mode !== mode) return;
    installed = models?.includes(rw.model);
  }
  const ok = remote || (!imageLocal && installed);
  $("#rewriteHintBtn").hidden = installed !== false;
  const sw = $("#useRewrite");
  if (!ok) sw.checked = false;
  else if (sw.disabled) sw.checked = true;
  sw.disabled = !ok;
  $("#btnRewrite").disabled = state.busy || !ok;
  sw.closest("label").title = ok ? "" : imageLocal ? "图片的改写要用 Gemini 或 OpenAI 端点（本地 9B 是视频专用）；Qwen 直接看得懂你的描述"
    : "没有安装本地改写模型：可以在设置改用 Gemini 或 OpenAI 端点，或直接用你写的描述生成";
  const name = { local: "本地小模型", gemini: "Gemini", openai: "OpenAI 端点" }[rw.provider || "local"];
  sw.closest("label").lastChild.textContent = ` ✨ 提示词改写（${name}）`;
}

function syncSegs() {
  for (const [key, id] of Object.entries(PREF_SEGS))
    for (const b of $(id).children) b.classList.toggle("active", b.dataset.v === state[key]);
}

const GEMINI_DEFAULTS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemma-4-26b-a4b-it"];

function setDatalist(id, names) {
  $(id).innerHTML = [...new Set(names)].map(n => `<option value="${esc(n)}">`).join("");
}

function showProvider(p) {
  for (const r of document.querySelectorAll("[name=provider]")) r.checked = r.value === p;
  for (const el of document.querySelectorAll(".prov-panel")) el.classList.toggle("on", el.dataset.panel === p);
}

function keyPlaceholder(el, has) {
  el.value = "";
  el.dataset.clear = "";
  el.placeholder = has ? "已保存（留空＝继续使用）" : "粘贴 API 密钥";
}

function modelFilename(name) { return name.split(/[\\/]/).pop(); }
function shortModelName(name) { return modelFilename(name).replace(/\.(safetensors|gguf|ckpt)$/i, ""); }

function updateFastHint() {
  if (!state.config) return;
  const fast = $("#fastMode").checked;
  const { config, effective_steps } = state.config;
  const sparse = config.sparse_attention === "on" || (config.sparse_attention === "fast" && fast);
  $("#fastHint").textContent = `${effective_steps[fast ? "fast" : "normal"][0]} 步 · ${sparse ? "稀疏加速" : "全注意力"}`;
}

function renderModelSettings() {
  const { config, effective_steps, lora_nodes } = state.config;
  const name = $("#cfgUnet").value;
  const info = state.unetInfo.get(name) || state.config.unet_info;
  if (!info) return;
  const steps = name === config.unet ? effective_steps : config[info.accelerated ? "steps" : "steps_unaccelerated"];
  $("#cfgModelSteps").textContent =
    `${info.label} · 快速 ${steps.fast[0]} 步 · 普通 ${steps.normal[0]} 步`;
  const turbo = $('[data-lora="404"]');
  if (turbo) {
    turbo.disabled = !info.needs_turbo_lora;
    const badge = $(".lora-skip", turbo.closest(".lora-row"));
    badge.hidden = !turbo.disabled;
    badge.textContent = lora_nodes.find(l => l.id === "404").auto_skip || "当前模型自动跳过";
  }
}

async function openSettings(provider) {
  if (!state.config || $("#settings").open) return;
  const { config: c, lora_nodes, unet_info } = state.config;
  const rw = c.rewriter;
  const [models, unetInfo] = await Promise.all([
    api("api/models").catch(e => { toast(e.message, true); return []; }),
    api("api/unets?describe=1").catch(() => ({})),
  ]);
  if ($("#settings").open) return;
  state.unetInfo = new Map(Object.entries(unetInfo));
  const unets = [...state.unetInfo.keys()].filter(Boolean);
  state.unetInfo.set(c.unet, unet_info);
  const options = names => [...new Set(names.filter(Boolean))].map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
  $("#cfgUnet").innerHTML = options([...(unets.includes(c.unet) ? [] : [c.unet]), ...unets]);
  $("#cfgUnet").value = c.unet;
  const ph3 = c.image.ph3.unet || "";
  const ph3Select = $("#cfgPh3Unet");
  ph3Select.length = 1;
  ph3Select.insertAdjacentHTML("beforeend", options([...unets, ph3]));
  ph3Select.value = ph3;
  $("#cfgSparse").value = c.sparse_attention;
  if (!models.includes(rw.model)) models.unshift(rw.model);
  $("#cfgModel").innerHTML = models.map(m => `<option ${m === rw.model ? "selected" : ""}>${esc(m)}</option>`).join("");
  $("#cfgThinking").checked = rw.thinking;
  $("#cfgMtp").value = rw.mtp;
  $("#cfgMaxLen").value = rw.max_length;
  $("#cfgTemp").value = rw.temperature;
  $("#cfgTopP").value = rw.top_p;
  $("#cfgSide").value = rw.image_side;
  keyPlaceholder($("#cfgGemKey"), rw.gemini.has_key);
  $("#cfgGemModel").value = rw.gemini.model || GEMINI_DEFAULTS[0];
  setDatalist("#gemModels", GEMINI_DEFAULTS);
  $("#cfgOaUrl").value = rw.openai.base_url || "";
  keyPlaceholder($("#cfgOaKey"), rw.openai.has_key);
  $("#cfgOaModel").value = rw.openai.model || "";
  for (const id of ["#gemResult", "#oaResult"]) { $(id).textContent = ""; $(id).className = "vres"; }
  showProvider(provider || rw.provider || "local");
  $("#cfgUrl").value = c.comfy_url;
  $("#cfgLoras").innerHTML = lora_nodes.map(l => {
    const group = (c.loras.disabled || []).includes(l.id) ? "disabled" : (c.loras.action || []).includes(l.id) ? "action" : "drama";
    return `<div class="lora-row"><div class="lora-details">
      <div class="lname" title="${esc(l.name)}">${esc(l.name)} <span class="hint">×${(+l.strength).toFixed(2)}</span></div>
      ${l.scope_note ? `<span class="hint">${esc(l.scope_note)}</span>` : ""}
      ${l.id === "404" ? `<span class="badge warn lora-skip" hidden></span>` : ""}
    </div><select data-lora="${l.id}" aria-label="${esc(l.name)}">
      <option value="drama">文戏（常驻）</option><option value="action" ${group === "action" ? "selected" : ""}>动作</option>
      <option value="disabled" ${group === "disabled" ? "selected" : ""}>停用</option>
    </select></div>`;
  }).join("");
  renderModelSettings();
  $("#settings").showModal();
  if (provider === "gemini") $("#cfgGemKey").focus();
}

function keyValue(el) { return el.dataset.clear ? "__CLEAR__" : el.value.trim(); }

function providerForm(p) {
  if (p === "gemini") return { api_key: $("#cfgGemKey").value.trim(), model: $("#cfgGemModel").value.trim() };
  return { base_url: $("#cfgOaUrl").value.trim(), api_key: $("#cfgOaKey").value.trim(), model: $("#cfgOaModel").value.trim() };
}

async function verifyProvider(p) {
  const out = $(p === "gemini" ? "#gemResult" : "#oaResult");
  out.className = "vres"; out.textContent = "连接中…";
  try {
    const r = await api("api/rewriter/test", { provider: p, conf: providerForm(p) });
    out.className = "vres ok";
    out.textContent = `✅ 端点可用（${(r.ms / 1000).toFixed(1)} 秒，回复「${r.reply}」）` + (r.models.length ? `，列表抓到 ${r.models.length} 个模型` : "");
    if (r.models.length) setDatalist(p === "gemini" ? "#gemModels" : "#oaModels", (p === "gemini" ? GEMINI_DEFAULTS : []).concat(r.models));
  } catch (e) {
    out.className = "vres bad"; out.textContent = "❌ " + e.message;
  }
}

async function saveSettings() {
  const c = structuredClone(state.config.config);
  c.unet = $("#cfgUnet").value || c.unet;
  c.image.ph3.unet = $("#cfgPh3Unet").value;
  c.sparse_attention = $("#cfgSparse").value;
  const provider = document.querySelector("[name=provider]:checked")?.value || "local";
  Object.assign(c.rewriter, {
    provider, model: $("#cfgModel").value, thinking: $("#cfgThinking").checked, mtp: $("#cfgMtp").value,
    max_length: +$("#cfgMaxLen").value, temperature: +$("#cfgTemp").value, top_p: +$("#cfgTopP").value,
    image_side: +$("#cfgSide").value,
    gemini: { api_key: keyValue($("#cfgGemKey")), model: $("#cfgGemModel").value.trim() || GEMINI_DEFAULTS[0] },
    openai: { base_url: $("#cfgOaUrl").value.trim(), api_key: keyValue($("#cfgOaKey")), model: $("#cfgOaModel").value.trim() },
  });
  c.comfy_url = $("#cfgUrl").value.trim();
  const sel = [...document.querySelectorAll("[data-lora]")];
  c.loras = { drama: [], action: [], disabled: [] };
  for (const s of sel) c.loras[s.value].push(s.dataset.lora);
  await api("api/config", c);
  await loadConfig();
  toast("设置已保存");
}

async function checkComfy() {
  const el = $("#comfyStatus");
  try {
    await api("api/models");
    el.textContent = "ComfyUI 已连接"; el.className = "pill status ok";
  } catch (e) {
    el.textContent = "ComfyUI 未连接"; el.className = "pill status bad";
  }
}

// ------------------------------------------------------------ wiring
function bind() {
  $("#fileInput").addEventListener("change", e => { uploadFiles([...e.target.files]); e.target.value = ""; });
  const dz = $("#dropZone");
  const isFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
  for (const ev of ["dragenter", "dragover"]) document.addEventListener(ev, e => { e.preventDefault(); if (isFiles(e)) dz.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) document.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove("over"); });
  document.addEventListener("drop", e => isFiles(e) && e.dataTransfer.files.length && uploadFiles([...e.dataTransfer.files]));

  // library folders: drag a card onto a folder (or onto 🧸 全部素材 to take it out)
  const lib = $(".library");
  lib.addEventListener("dragstart", e => {
    const card = e.target.closest?.(".card");
    if (!card) return;
    e.dataTransfer.setData("application/x-h3t-asset", card.dataset.id);
    e.dataTransfer.effectAllowed = "move";
    card.classList.add("dragging");
  });
  lib.addEventListener("dragend", e => e.target.closest?.(".card")?.classList.remove("dragging"));
  const dropTarget = e => e.target.closest?.(".folder, [data-crumb=root]");
  lib.addEventListener("dragover", e => {
    const t = dropTarget(e);
    if (t && [...e.dataTransfer.types].includes("application/x-h3t-asset")) { e.preventDefault(); t.classList.add("drop"); }
  });
  lib.addEventListener("dragleave", e => dropTarget(e)?.classList.remove("drop"));
  lib.addEventListener("drop", e => {
    const t = dropTarget(e);
    const id = e.dataTransfer.getData("application/x-h3t-asset");
    if (!t || !id) return;
    e.preventDefault();
    t.classList.remove("drop");
    moveAssets([id], t.dataset.folder || null).catch(err => toast(err.message, true));
  });
  $("#crumbs").addEventListener("click", e => { if (e.target.dataset.crumb === "root") { state.folder = null; renderLibrary(); } });
  $("#btnNewFolder").addEventListener("click", () => {
    const name = prompt("文件夹名称（例：第三晚短剧、角色定装）", "新文件夹");
    if (name !== null) folderAction({ action: "create", name }).catch(err => toast(err.message, true));
  });

  // settings: provider tabs, verify, clear stored keys, fast-mode hint
  $("#cfgProvider").addEventListener("change", e => showProvider(e.target.value));
  $("#settings").addEventListener("click", e => {
    if (e.target.dataset.verify) verifyProvider(e.target.dataset.verify);
    const k = e.target.dataset.clearKey;
    if (k) {
      const el = $(k === "gemini" ? "#cfgGemKey" : "#cfgOaKey");
      el.value = ""; el.dataset.clear = "1"; el.placeholder = "保存后会删除已存的密钥";
    }
  });
  for (const id of ["#cfgGemKey", "#cfgOaKey"]) $(id).addEventListener("input", e => (e.target.dataset.clear = ""));
  $("#fastMode").addEventListener("change", () => { updateFastHint(); savePrefs(); });
  $("#agentPlanner").addEventListener("change", savePrefs);
  $("#cfgUnet").addEventListener("change", renderModelSettings);
  $("#topTabs").addEventListener("click", e => {
    const b = e.target.closest("[data-top]");
    if (b && !b.disabled) { setTop(b.dataset.top); savePrefs(); }
  });
  $("#modeTabs").addEventListener("click", e => {
    const b = e.target.closest("[data-mode]");
    if (b) { setMode(b.dataset.mode); savePrefs(); }
  });
  $("#libTabs").addEventListener("click", e => {
    if (!e.target.dataset.kind) return;
    state.libKind = e.target.dataset.kind;
    for (const b of $("#libTabs").children) b.classList.toggle("active", b === e.target);
    renderLibrary();
  });
  $("#libGrid").addEventListener("click", async e => {
    const folderEl = e.target.closest(".folder");
    if (folderEl) {
      const fid = folderEl.dataset.folder;
      const fact = e.target.dataset.fact || "open";
      const f = state.folders.find(x => x.id === fid);
      if (fact === "open") { state.folder = fid; renderLibrary(); }
      if (fact === "rename") {
        const name = prompt("新的文件夹名称", f.name);
        if (name) folderAction({ action: "rename", id: fid, name }).catch(err => toast(err.message, true));
      }
      if (fact === "delete" && confirm(`删除文件夹「${f.name}」？里面的素材不会被删，会移回全部素材。`))
        folderAction({ action: "delete", id: fid }).catch(err => toast(err.message, true));
      return;
    }
    const act = e.target.dataset.act;
    const id = e.target.closest(".card")?.dataset.id;
    if (act === "add") addToTray(id);
    if (act === "first" || act === "last") {
      const other = act === "first" ? "last" : "first";
      if (state[other] === id) state[other] = null;
      state[act] = id;
      renderSlots();
    }
    if (act === "del" && confirm("确定要从素材库删除这个素材？")) {
      await api("api/library/delete", { id });
      const i = state.tray.findIndex(t => t.id === id);
      if (i >= 0) removeFromTray(i);
      await loadLibrary();
    }
  });
  $("#framesArea").addEventListener("click", e => {
    const slot = e.target.dataset.clear;
    if (slot) { state[slot] = null; renderSlots(); }
  });
  $("#tray").addEventListener("click", e => {
    const chip = e.target.closest(".chip");
    if (!chip || e.target.tagName === "INPUT") return;
    const i = +chip.dataset.i;
    if (e.target.dataset.act === "remove") removeFromTray(i);
    if (e.target.dataset.act === "insert") insertMention(trayLabels()[i].label);
  });
  $("#tray").addEventListener("change", e => {
    const i = +e.target.closest(".chip").dataset.i;
    if (e.target.dataset.act === "vaudio") state.tray[i].use_audio = e.target.checked;
    if (e.target.dataset.act === "extend") setExtend(i, e.target.checked);
  });

  const ta = $("#prompt");
  ta.addEventListener("input", () => { renderHighlight(); updateMentionMenu(); markStale(); });
  ta.addEventListener("scroll", () => ($("#editorBackdrop").scrollTop = ta.scrollTop));
  ta.addEventListener("click", updateMentionMenu);
  ta.addEventListener("blur", () => setTimeout(closeMenu, 150));
  ta.addEventListener("keydown", e => {
    if (e.isComposing) return;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      if (menu.open || state.busy || e.repeat) return;
      if (state.mode === "agent") startAgent().catch(err => toast(err.message, true));
      else doGenerate();
      return;
    }
    if (!menu.open) return;
    if (e.key === "Escape") return closeMenu();
    if (!menu.items.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      menu.index = (menu.index + (e.key === "ArrowDown" ? 1 : -1) + menu.items.length) % menu.items.length;
      updateMentionMenu();
    } else if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      insertMention(menu.items[menu.index].label, menu.start);
    }
  });
  new ResizeObserver(() => ($("#editorBackdrop").style.height = ta.offsetHeight + "px")).observe(ta);
  $("#mentionMenu").addEventListener("mousedown", e => {
    const mi = e.target.closest(".mi");
    if (mi) { e.preventDefault(); insertMention(menu.items[+mi.dataset.i].label, menu.start); }
  });

  for (const [key, id] of Object.entries(PREF_SEGS))
    $(id).addEventListener("click", e => { if (e.target.dataset.v) { state[key] = e.target.dataset.v; syncSegs(); savePrefs(); } });
  $("#seconds").addEventListener("input", e => { $("#secondsVal").textContent = e.target.value; markStale(); savePrefs(); });
  $("#skill").addEventListener("change", markStale);
  $("#btnRewrite").addEventListener("click", () => doRewrite().catch(e => toast(e.message, true)));
  $("#btnGenerate").addEventListener("click", doGenerate);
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
      e.target.disabled = true;
      try {
        await api("api/agent/delete", { id: run });
        toast("已删除短片剧本");
        await loadRuns(true);
      } catch (err) {
        toast(err.message, true);
      } finally {
        e.target.disabled = false;
      }
    }
  });

  $("#jobList").addEventListener("click", async e => {
    const card = e.target.closest(".job");
    const job = state.jobs.find(j => j.id === card?.dataset.id);
    if (!job) return;
    if (e.target.dataset.tab) { state.videoTab[job.id] = e.target.dataset.tab; renderJobs(); return; }
    const act = e.target.dataset.act;
    try {
      if (act === "reuse") reuseJob(job);
      if (act === "copy") { await navigator.clipboard.writeText(job.final_prompt); toast("已复制"); }
      if (act === "tolib") {
        toast("加入素材库中…");
        const item = await api("api/library/from_job", { id: job.id, folder: state.folder });
        state.library.unshift(item);
        renderLibrary();
        toast("已加入素材库，可以拿来延伸或当参考 🧵");
      }
      if (act === "tovideo") await imageToVideo(job);
      if (act === "cancel") {
        e.target.disabled = true;
        try {
          await api("api/jobs/cancel", { id: job.id });
          toast("任务已取消");
          await loadJobs();
        } finally {
          e.target.disabled = false;
        }
      }
      if (act === "del") {
        e.target.disabled = true;
        try {
          const res = await api("api/jobs/delete", { id: job.id });
          if (res.failed_files?.length) toast(`已删除记录，部分文件删除失败：${res.failed_files.join("；")}`, true);
          else toast(res.deleted_files > 0 ? "已删除任务及对应文件" : "已删除任务记录");
          await loadJobs();
        } finally {
          e.target.disabled = false;
        }
      }
    } catch (err) { toast(err.message, true); }
  });

  $("#openSettings").addEventListener("click", () => openSettings());
  $("#activeModel").addEventListener("click", () => openSettings());
  $("#rewriteHintBtn").addEventListener("click", () => openSettings("gemini"));
  $("#saveSettings").addEventListener("click", e => { e.preventDefault(); saveSettings().then(() => $("#settings").close()).catch(err => toast(err.message, true)); });
}

(async function init() {
  try {
    await loadConfig();
  } catch (e) { toast(e.message, true); }
  loadPrefs();
  syncSegs();
  updateFastHint();
  setTop(state.top);
  bind();
  try {
    await loadLibrary();
  } catch (e) { toast(e.message, true); }
  loadJobs();
  checkComfy();
  setInterval(checkComfy, 30000);
})();
