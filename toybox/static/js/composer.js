import {
  $, $$, state, api, pollDriveSync, toast, esc, assetById, thumbStyle, fmtEta, savePrefs, syncSegs, PREF_SEGS,
  KIND_LABEL, KIND_ICON, MENTION_RE, MENTION_KIND, PLACEHOLDER, REF_HINT, PICTURE_TRAY, TASK_NAME,
} from "./state.js";

import { renderLibrary } from "./library.js";

import { checkRewriter } from "./settings.js";

function trayLabels() {
  const counters = { image: 0, video: 0, audio: 0 };
  return state.tray.map(t => {
    const a = assetById(t.id);
    if (t.extend) return { ...t, asset: a, label: null };
    counters[a.kind] += 1;
    return { ...t, asset: a, label: KIND_LABEL[a.kind] + counters[a.kind] };
  });
}

export function renderTray() {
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

export function addToTray(id) {
  if (state.tray.some(t => t.id === id)) return;
  const kind = assetById(id).kind;
  if (PICTURE_TRAY.has(state.mode) && kind !== "image") return toast("这里只能用图片当参考", true);
  const limits = { image: state.mode === "image" ? imageLimit() : 9, video: 3, audio: 3 };
  if (state.tray.filter(t => assetById(t.id).kind === kind && !t.extend).length >= limits[kind])
    return toast(`${KIND_LABEL[kind]}最多 ${limits[kind]} 个`, true);
  state.tray.push({ id, use_audio: true, extend: false });
  renderTray();
  renderLibrary();
}

export function imageLimit() {
  return state.config?.config?.image?.engine === "ph3" ? 8 : 9;
}

export function updateRefHint() {
  $("#refHint").innerHTML = state.mode === "image" ? REF_HINT.image(imageLimit()) : REF_HINT[state.mode] || REF_HINT.ref;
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

export function removeFromTray(index) {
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

// frame slots
export function renderSlots() {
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

// modes
export function setTop(top) {
  state.top = top;
  for (const b of $("#topTabs").children) b.classList.toggle("active", b.dataset.top === top);
  setMode(top === "video" ? state.videoMode : top);
}

function setMode(mode) {
  state.mode = mode;
  closeMenu();
  if (!PICTURE_TRAY.has(mode)) state.videoMode = mode;
  const isImage = mode === "image", isAgent = mode === "agent";
  const group = isImage ? "image" : isAgent ? "agent" : "video";
  for (const b of $("#modeTabs").children) b.classList.toggle("active", b.dataset.mode === mode);
  $("#modeTabs").hidden = group !== "video";
  for (const el of $$(".opt[data-only]")) el.hidden = !el.dataset.only.split(" ").includes(group);
  $("#refArea").hidden = !(mode === "ref" || PICTURE_TRAY.has(mode));
  updateRefHint();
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

// editor: highlight + @ menu
export function renderHighlight() {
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

// rewrite + generate
function requestBody() {
  return {
    mode: state.mode, prompt: $("#prompt").value, tray: state.mode === "ref" || state.mode === "image" ? state.tray : [],
    image_size: state.imageSize,
    first_id: state.mode === "frames" ? state.first : null, last_id: state.mode === "frames" ? state.last : null,
    seconds: +$("#seconds").value, aspect: state.aspect, resolution: state.resolution, intensity: state.intensity,
    skill: $("#skill").value, seed: $("#seed").value === "" ? null : +$("#seed").value, fast: $("#fastMode").checked,
  };
}
export const signature = () => { const b = requestBody(); return JSON.stringify([b.mode, b.prompt, b.tray, b.first_id, b.last_id, b.mode === "image" ? 0 : b.seconds, b.skill]); };

export function markStale() {
  if ($("#rewriteBox").hidden) return;
  $("#rewriteStale").hidden = state.rewriteSig === signature();
}

export function setBusy(busy, label) {
  state.busy = busy;
  $("#btnGenerate").disabled = busy;
  $("#btnRewrite").disabled = busy || $("#useRewrite").disabled;
  $("#btnAgent").disabled = busy;
  const planBtn = $("#btnAgentPlan");
  if (planBtn) planBtn.disabled = busy;
  $("#btnGenerate").textContent = busy ? label : state.mode === "image" ? "🖼 生成图片" : "🎬 生成视频";
}

function validate() {
  const body = requestBody();
  if (!body.prompt.trim()) throw new Error("请先写一段描述喔");
  if (body.mode === "image" && body.tray.filter(t => assetById(t.id)?.kind === "image" && !t.extend).length > imageLimit())
    throw new Error(`图片最多 ${imageLimit()} 张，请移除多余的参考图`);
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

let rewriteSeq = 0;
let rewritingPreview = false;

export function cancelRewritePreview() {
  rewriteSeq += 1;
  if (!rewritingPreview) return;
  rewritingPreview = false;
  rewriteTimer(false);
  setBusy(false);
  $("#btnRewrite").textContent = "改写预览";
}

async function doRewrite() {
  const body = validate();
  const sig = signature();
  const seq = ++rewriteSeq;
  rewritingPreview = true;
  setBusy(true, "改写中…");
  $("#btnRewrite").textContent = "改写中…";
  rewriteTimer(true);
  try {
    const r = await api("api/rewrite", body);
    if (seq !== rewriteSeq) return null;
    $("#rewriteText").value = r.prompt;
    $("#rewriteMeta").textContent = `· ${TASK_NAME[r.task] || r.task} · ${r.seconds_used} 秒`;
    $("#rewriteBox").hidden = false;
    $("#rewriteBox").open = true;
    state.rewriteSig = sig;
    if (state.config) state.config.rewrite_seconds = r.seconds_used;
    markStale();
    return r.prompt;
  } catch (e) {
    if (seq !== rewriteSeq) return null;
    throw e;
  } finally {
    if (seq === rewriteSeq) {
      rewritingPreview = false;
      rewriteTimer(false);
      setBusy(false);
      $("#btnRewrite").textContent = "改写预览";
    }
  }
}

export async function doGenerate(loadJobs) {
  if (state.busy) return;
  try {
    const body = validate();
    if ($("#useRewrite").checked) {
      if (state.rewriteSig === signature() && $("#rewriteText").value.trim()) {
        body.final_prompt = $("#rewriteText").value;
      } else {
        body.rewrite = true;
      }
    }
    setBusy(true, "送出中…");
    await api("api/generate", body);
    pollDriveSync(true);
    toast(body.rewrite ? "已丢进队列，后台改写提示词中 ✨" : "丢进玩具箱了！🎁");
  } catch (e) {
    toast(e.message, true);
    return;
  } finally {
    setBusy(false);
  }
  await loadJobs().catch(e => toast(e.message, true));
}

export function bindComposer({ startAgent, loadJobs }) {
  $("#topTabs").addEventListener("click", e => {
    const b = e.target.closest("[data-top]");
    if (b && !b.disabled) { setTop(b.dataset.top); savePrefs(); }
  });
  $("#modeTabs").addEventListener("click", e => {
    const b = e.target.closest("[data-mode]");
    if (b) { setMode(b.dataset.mode); savePrefs(); }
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
      else doGenerate(loadJobs);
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
  $("#skill").addEventListener("change", () => { markStale(); savePrefs(); });
  $("#useRewrite").addEventListener("change", e => {
    state.useRewrite = e.target.checked;
    savePrefs();
  });
  $("#btnRewrite").addEventListener("click", () => doRewrite().catch(e => toast(e.message, true)));
  $("#btnGenerate").addEventListener("click", () => doGenerate(loadJobs));
}
