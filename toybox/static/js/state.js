export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export const KIND_LABEL = { image: "图片", video: "视频", audio: "音频" };
export const KIND_ICON = { image: "🖼", video: "🎬", audio: "🎵" };
export const MENTION_RE = /@(圖片|图片|Image|影片|视频|Video|音訊|音频|Audio)\s?(\d+)/gi;
export const MENTION_KIND = { "圖片": "image", "图片": "image", image: "image", "影片": "video", "视频": "video", video: "video", "音訊": "audio", "音频": "audio", audio: "audio" };
export const PLACEHOLDER = {
  ref: "描述你想要的视频，输入 @ 选择参考素材。\n例：@图片1 的少女在月夜花田举起大镰刀，转身轻声说：「今晚的月色，很适合收割。」\n要接续一段视频：把它加进参考、切成「延伸」，再写接下来发生什么。",
  frames: "描述从首帧走到尾帧之间发生什么（只放一张也可以）。\n例：她放下手上的书，起身走到窗边拉开窗帘，阳光洒进整个房间。",
  text: "用文字描述整段视频：画面、动作、对白、声音。\n例：深夜的便利商店，店员一边打哈欠一边补货，门铃突然响起，一只淋湿的橘猫走了进来。",
  agent: "一句话说你想要的短片，参考图会自动分配到每一段。\n例：@图片1 的少女在月下花田遇见一只迷路的小狐狸，最后抱着它一起回家。\n做好之后，可以在下面用一句话修改（例：第二段改成下雨），只会重做受影响的段落。",
  image: "描述你想要的画面；有参考图就用 @ 标记它们。\n例：@图片1 的女孩穿着 @图片2 的外套，站在雨夜的霓虹街口，回头看镜头。\n画好之后按「🎬 变成视频」，这张图就会直接当首帧动起来。",
};
export const TASK_NAME = { Ref2VA: "参考", T2VA: "纯文字", I2VA: "首帧", FL2VA: "首尾帧", L2VA: "尾帧", T2I: "文生图", Edit: "参考生图" };
export const REF_HINT = {
  ref: "在素材库按「＋参考」加入，再用 <b>@</b> 标记；视频可以切成「延伸」",
  image: limit => `最多 ${limit} 张参考图，用 <b>@</b> 标记；不标记就照顺序全部使用`,
  agent: "角色、场景的参考图（照顺序叫 图片1、图片2…），规划模型会决定每一段用哪几张",
};
// tray-using modes that only take pictures
export const PICTURE_TRAY = new Set(["image", "agent"]);

export const state = {
  library: [], folders: [], folder: null, tray: [], libKind: "all", mode: "ref", first: null, last: null,
  aspect: "auto", resolution: "720P", intensity: "off", imageSize: "1.3K", top: "video", videoMode: "ref",
  useRewrite: true,
  config: null, unetInfo: new Map(), rewriterModels: null, rewriteSig: null, busy: false, jobs: [], seenStatus: {}, videoTab: {},
};

export const PREF_SEGS = { aspect: "#aspectSeg", resolution: "#resSeg", intensity: "#intensitySeg", imageSize: "#imgSizeSeg" };
const PREF_RANGES = ["seconds", "agentSeconds"];

export function loadPrefs(prefs = state.config?.ui_prefs) {
  if (!prefs || typeof prefs !== "object" || Array.isArray(prefs)) return;

  for (const [key, id] of Object.entries(PREF_SEGS)) {
    if ([...$(id).children].some(b => b.dataset.v && b.dataset.v === prefs[key])) state[key] = prefs[key];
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
  if ([...$("#skill").options].some(o => o.value === prefs.skill)) $("#skill").value = prefs.skill;
  if (typeof prefs.useRewrite === "boolean") {
    state.useRewrite = prefs.useRewrite;
    if (!$("#useRewrite").disabled) $("#useRewrite").checked = state.useRewrite;
  }
}

function collectPrefs() {
  const { aspect, resolution, intensity, imageSize, top, videoMode, useRewrite } = state;
  return {
    aspect, resolution, intensity, imageSize, top, videoMode, useRewrite,
    seconds: +$("#seconds").value, agentSeconds: +$("#agentSeconds").value,
    fastMode: $("#fastMode").checked, agentPlanner: $("#agentPlanner").value, skill: $("#skill").value,
  };
}

let prefsTimer = null;
let pendingPrefs = null;
let savingPrefs = false;
let flushOnHide = false;

export function savePrefs() {
  pendingPrefs = collectPrefs();
  if (state.config) state.config.ui_prefs = pendingPrefs;
  clearTimeout(prefsTimer);
  flushOnHide = false;
  prefsTimer = setTimeout(() => {
    prefsTimer = null;
    sendPendingPrefs();
  }, 250);
}

async function sendPendingPrefs() {
  if (savingPrefs || prefsTimer !== null || !pendingPrefs) return;
  const payload = pendingPrefs;
  const keepalive = flushOnHide;
  pendingPrefs = null;
  flushOnHide = false;
  savingPrefs = true;
  try {
    if (keepalive) {
      const body = new Blob([JSON.stringify(payload)], { type: "application/json" });
      if (navigator.sendBeacon?.("api/ui-prefs", body)) return;
      const response = await fetch("api/ui-prefs", { method: "POST", body, keepalive: true });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
    } else {
      await api("api/ui-prefs", payload);
      pollDriveSync(true);
    }
  } catch (error) {
    console.warn("保存界面偏好失败", error);
  } finally {
    savingPrefs = false;
    sendPendingPrefs();
  }
}

function flushPrefs() {
  if (!pendingPrefs) return;
  clearTimeout(prefsTimer);
  prefsTimer = null;
  flushOnHide = true;
  // Wait for an older POST so it cannot overwrite the latest snapshot.
  sendPendingPrefs();
}

window.addEventListener("pagehide", flushPrefs);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") flushPrefs();
});

export async function api(path, body, raw) {
  const opt = body === undefined ? {} : raw ? { method: "POST", body, headers: raw } :
    { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } };
  const r = await fetch(path, opt);
  const text = await r.text();
  let data;
  try { data = JSON.parse(text); }
  catch { throw new Error(`服务暂时无响应（HTTP ${r.status}），请稍候重试`); }
  if (!r.ok || data?.error) throw new Error(data?.error || `请求失败（HTTP ${r.status}）`);
  return data;
}

export function uploadWithProgress(path, file, headers, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    for (const [key, value] of Object.entries(headers || {})) xhr.setRequestHeader(key, value);
    if (onProgress) {
      xhr.upload.addEventListener("progress", e => {
        if (e.lengthComputable) onProgress(e.loaded, e.total);
      });
    }
    xhr.addEventListener("load", () => {
      let data;
      try { data = JSON.parse(xhr.responseText); }
      catch { return reject(new Error(`服务暂时无响应（HTTP ${xhr.status}），请稍候重试`)); }
      if (xhr.status < 200 || xhr.status >= 300 || data?.error) {
        return reject(new Error(data?.error || `请求失败（HTTP ${xhr.status}）`));
      }
      resolve(data);
    });
    xhr.addEventListener("error", () => reject(new Error("网络中断，上传失败")));
    xhr.addEventListener("abort", () => reject(new Error("上传已取消")));
    xhr.send(file);
  });
}

export function toast(msg, isError) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), isError ? 7000 : 2800);
}

export async function chooseDialog({ title, message, actions }) {
  const dialog = $("#choiceDialog");
  if (dialog.open) return null;

  $("#choiceTitle").textContent = title;
  $("#choiceMessage").textContent = message;
  $("#choiceActions").replaceChildren(...actions.map(({ value, label, cls }) => {
    const button = document.createElement("button");
    button.className = cls ? "pill " + cls : "pill";
    button.value = value;
    button.textContent = label;
    button.autofocus = value === "cancel";
    return button;
  }));
  dialog.returnValue = "";

  const dismiss = e => { if (e.target === dialog) dialog.close(); };
  dialog.showModal();
  dialog.addEventListener("click", dismiss);
  return new Promise(resolve => {
    dialog.addEventListener("close", () => {
      dialog.removeEventListener("click", dismiss);
      const value = dialog.returnValue;
      resolve(value && value !== "cancel" ? value : null);
    }, { once: true });
  });
}

export const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
export const assetById = id => state.library.find(a => a.id === id);
export const thumbStyle = a => a.thumb ? `style="background-image:url('library/${a.thumb}')"` : "";

export function fmtEta(sec) {
  if (sec == null) return "";
  if (sec < 6) return "快好了！";
  const m = Math.floor(sec / 60), s = Math.round(sec % 60);
  return "还要约 " + (m ? `${m} 分 ` : "") + `${s} 秒`;
}

export function shortModelName(name) {
  const basename = name.split(/[\\/]/).pop().replace(/\.(safetensors|gguf|ckpt)$/i, "");
  const lower = basename.toLowerCase();
  if (lower.includes("sulphur3") && lower.includes("turbofusion")) return "Sulphur-3 TurboFusion";
  if (lower.includes("s3_w4a8")) return "Sulphur-3 W4A8";
  if (lower.includes("s3_raw_int8")) return "Sulphur-3 Raw INT8";
  return basename;
}

export function syncSegs() {
  for (const [key, id] of Object.entries(PREF_SEGS))
    for (const b of $(id).children) b.classList.toggle("active", b.dataset.v === state[key]);
}

let driveSyncTimer = null;
let driveSyncData = null;
let driveSyncInFlight = false;

function fmtSyncTime(ts) {
  if (!ts) return "";
  try {
    return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch {
    return "";
  }
}

export function renderDriveSync(info) {
  const el = $("#driveSyncStatus");
  if (!el || !info) return;
  driveSyncData = info;
  if (!info.enabled) {
    el.hidden = true;
    clearTimeout(driveSyncTimer);
    driveSyncTimer = null;
    return;
  }
  el.hidden = false;
  el.className = `pill sync-pill ${info.state || "synced"}`;
  if (info.state === "syncing") {
    el.textContent = `☁️ 同步中 (${info.pending})`;
    el.title = `正在后台同步 ${info.pending} 项到 Google Drive，请稍候再断开 Colab`;
  } else if (info.state === "error") {
    el.textContent = `☁️ 同步失败 (${info.failed})`;
    el.title = `有 ${info.failed} 项未同步到 Google Drive：${info.last_error || "未知错误"}（点击重试）`;
  } else {
    el.textContent = "☁️ 云已同步";
    const when = fmtSyncTime(info.last_synced_at);
    el.title = when
      ? `Google Drive 已全部同步（本次已同步 ${info.synced} 项，最近 ${when}）`
      : "Google Drive 已连接，有新改动时会自动后台同步";
  }
  scheduleDriveSync(info.state === "syncing");
}

function scheduleDriveSync(fast) {
  clearTimeout(driveSyncTimer);
  if (!driveSyncData?.enabled) return;
  const delay = document.hidden ? 20000 : fast ? 1500 : 15000;
  driveSyncTimer = setTimeout(() => pollDriveSync(false), delay);
}

export async function pollDriveSync(immediate = false) {
  if (driveSyncData && !driveSyncData.enabled) return;
  if (driveSyncInFlight) {
    if (immediate) scheduleDriveSync(true);
    return;
  }
  driveSyncInFlight = true;
  clearTimeout(driveSyncTimer);
  try {
    renderDriveSync(await api("api/sync"));
  } catch {
    if (driveSyncData?.enabled) scheduleDriveSync(false);
  } finally {
    driveSyncInFlight = false;
  }
}

export function bindDriveSync() {
  const el = $("#driveSyncStatus");
  if (!el) return;
  el.addEventListener("click", async () => {
    if (!driveSyncData?.enabled) return;
    if (driveSyncData.state === "error") {
      try {
        renderDriveSync(await api("api/sync/retry", {}));
        toast("已重新触发 Google Drive 同步 ☁️");
      } catch (err) {
        toast(`重试同步失败：${err.message}`, true);
      }
      return;
    }
    await pollDriveSync(true);
    if (driveSyncData.state === "syncing") {
      toast(`正在同步 ${driveSyncData.pending} 项到 Google Drive…`);
    } else if (driveSyncData.state === "error") {
      toast(`同步失败：${driveSyncData.last_error || "请点击重试"}`, true);
    } else {
      const when = fmtSyncTime(driveSyncData.last_synced_at);
      toast(when ? `Google Drive 已全部同步（最近 ${when}）☁️` : "Google Drive 已全部同步 ☁️");
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && driveSyncData?.enabled) pollDriveSync(true);
  });
}
