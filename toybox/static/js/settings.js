import { $, $$, state, api, toast, esc, shortModelName, syncSegs, savePrefs, renderDriveSync } from "./state.js";
import { markStale, updateRefHint } from "./composer.js";

export async function loadConfig() {
  state.config = await api("api/config");
  if (state.config.drive_sync) renderDriveSync(state.config.drive_sync);
  syncAgentLimit(state.config.config.agent.max_seconds);
  updateRefHint();
  const model = state.config.config.unet || "";
  $("#activeModel span").textContent = shortModelName(model) || "主模型";
  $("#activeModel").title = model;
  $("#activeModel").disabled = !model;
  updateFastHint();
  const skill = $("#skill");
  const selectedSkill = skill.value;
  skill.innerHTML = `<option value="">不使用</option>` +
    state.config.skills.map(s => `<option value="${esc(s.id)}">${esc(s.title)}</option>`).join("");
  if ([...skill.options].some(o => o.value === selectedSkill)) skill.value = selectedSkill;
  $("#aspectSeg").innerHTML = `<button data-v="auto" title="首尾帧跟着首帧、延伸跟着原片；生图跟着第一张参考图">自动</button>` +
    state.config.aspects.map(a => `<button data-v="${a}">${a}</button>`).join("");
  $("#imgSizeSeg").innerHTML = (state.config.image_sizes || []).map(v => `<button data-v="${v}">${v}</button>`).join("");
  syncSegs();
  checkRewriter();
}

function syncAgentLimit(limit) {
  const input = $("#agentSeconds");
  const value = Math.min(+input.value, limit);
  input.max = limit;
  input.value = value;
  $("#agentSecondsVal").textContent = input.value;
}

// The rewriter is optional (Colab can skip its 7 GB download): without it, the switch turns off.
export async function checkRewriter() {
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
  sw.checked = ok ? state.useRewrite : false;
  sw.disabled = !ok;
  $("#btnRewrite").disabled = state.busy || !ok;
  sw.closest("label").title = ok ? "" : imageLocal ? "图片的改写要用 Gemini 或 OpenAI 端点（本地 9B 是视频专用）；Qwen 直接看得懂你的描述"
    : "没有安装本地改写模型：可以在设置改用 Gemini 或 OpenAI 端点，或直接用你写的描述生成";
  const name = { local: "本地小模型", gemini: "Gemini", openai: "OpenAI 端点" }[rw.provider || "local"];
  sw.closest("label").lastChild.textContent = ` ✨ 提示词改写（${name}）`;
}

const GEMINI_DEFAULTS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemma-4-26b-a4b-it"];

function setDatalist(id, names) {
  $(id).innerHTML = [...new Set(names)].map(n => `<option value="${esc(n)}">`).join("");
}

function showProvider(p) {
  for (const r of $$("[name=provider]")) r.checked = r.value === p;
  for (const el of $$(".prov-panel")) el.classList.toggle("on", el.dataset.panel === p);
}

function keyPlaceholder(el, has) {
  el.value = "";
  el.dataset.clear = "";
  el.placeholder = has ? "已保存（留空＝继续使用）" : "粘贴 API 密钥";
}

export function updateFastHint() {
  if (!state.config) return;
  const fast = $("#fastMode").checked;
  const { config, effective_steps } = state.config;
  const sparse = config.sparse_attention === "on" || (config.sparse_attention === "fast" && fast);
  const sparseLabel = config.sparse_method === "sol-attn" ? "Sol 稀疏加速" : "Spark 稀疏加速";
  $("#fastHint").textContent = `${effective_steps[fast ? "fast" : "normal"][0]} 步 · ${sparse ? sparseLabel : "全注意力"}`;
}

function renderModelSettings() {
  const { config, effective_steps, lora_nodes } = state.config;
  const name = $("#cfgUnet").value;
  const info = name === config.unet ? state.config.unet_info : state.unetInfo.get(name) || state.config.unet_info;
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

let settingsSequence = 0;

function setModelOptions(id, names, selected, fallbackLabel = "") {
  const select = $(id);
  select.innerHTML = (fallbackLabel ? `<option value="">${esc(fallbackLabel)}</option>` : "") +
    [...new Set([selected, ...names].filter(Boolean))].map(name => `<option value="${esc(name)}">${esc(name)}</option>`).join("");
  if (selected || fallbackLabel) select.value = selected;
}

function renderModelOptions(unet, ph3, model) {
  const unets = [...state.unetInfo.keys()];
  setModelOptions("#cfgUnet", unets, unet);
  setModelOptions("#cfgPh3Unet", unets, ph3, "跟随视频主模型");
  setModelOptions("#cfgModel", state.rewriterModels || [], model);
  renderModelSettings();
}

async function refreshModels(force = false) {
  const sequence = ++settingsSequence;
  const [models, unets] = await Promise.allSettled([
    api(force ? "api/models?refresh=1" : "api/models"),
    api(force ? "api/unets?describe=1&refresh=1" : "api/unets?describe=1"),
  ]);
  if (sequence !== settingsSequence || !$("#settings").open) return;
  if (models.status === "fulfilled") state.rewriterModels = models.value;
  if (unets.status === "fulfilled") state.unetInfo = new Map(Object.entries(unets.value));
  renderModelOptions($("#cfgUnet").value, $("#cfgPh3Unet").value, $("#cfgModel").value);
  if (force) {
    const failed = [models, unets].find(result => result.status === "rejected");
    if (failed) toast(failed.reason.message, true);
  }
}

function syncSparseControls() {
  const off = $("#cfgSparse").value === "off";
  $("#cfgSparseMethod").disabled = off;
  $("#cfgSparseRefs").disabled = off;
}

function openSettings(provider) {
  const dialog = $("#settings");
  if (!state.config || dialog.open || $("#saveSettings").disabled) return;
  const { config: c, lora_nodes } = state.config;
  const rw = c.rewriter;
  $("#cfgSparse").value = c.sparse_attention;
  $("#cfgSparseMethod").value = c.sparse_method || "spark-attn";
  $("#cfgSparseRefs").value = c.sparse_refs || "auto";
  syncSparseControls();
  $("#cfgForecastCache").value = c.forecast_cache || "auto";
  $("#cfgAgentMax").value = c.agent.max_seconds;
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
  renderModelOptions(c.unet, c.image.ph3.unet || "", rw.model);
  dialog.showModal();
  if (provider === "gemini") $("#cfgGemKey").focus();
  refreshModels();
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
  const previous = state.config.config.rewriter;
  const c = structuredClone(state.config.config);
  c.unet = $("#cfgUnet").value || c.unet;
  c.image.ph3.unet = $("#cfgPh3Unet").value;
  c.sparse_attention = $("#cfgSparse").value;
  c.sparse_method = $("#cfgSparseMethod").value;
  c.sparse_refs = $("#cfgSparseRefs").value;
  c.forecast_cache = $("#cfgForecastCache").value;
  c.agent.max_seconds = $("#cfgAgentMax").value;
  const provider = $("[name=provider]:checked")?.value || "local";
  Object.assign(c.rewriter, {
    provider, model: $("#cfgModel").value, thinking: $("#cfgThinking").checked, mtp: $("#cfgMtp").value,
    max_length: +$("#cfgMaxLen").value, temperature: +$("#cfgTemp").value, top_p: +$("#cfgTopP").value,
    image_side: +$("#cfgSide").value,
    gemini: { api_key: keyValue($("#cfgGemKey")), model: $("#cfgGemModel").value.trim() || GEMINI_DEFAULTS[0] },
    openai: { base_url: $("#cfgOaUrl").value.trim(), api_key: keyValue($("#cfgOaKey")), model: $("#cfgOaModel").value.trim() },
  });
  c.comfy_url = $("#cfgUrl").value.trim();
  const sel = $$("[data-lora]");
  c.loras = { drama: [], action: [], disabled: [] };
  for (const s of sel) c.loras[s.value].push(s.dataset.lora);
  await api("api/config", c);
  const next = c.rewriter;
  if (previous.provider !== next.provider || previous.model !== next.model ||
      previous.gemini.model !== next.gemini.model || previous.openai.model !== next.openai.model) {
    state.rewriteSig = null;
    markStale();
  }
  $("#settings").close();
  try {
    await loadConfig();
    toast("设置已保存");
  } catch (err) { toast(`设置已保存，重新读取失败：${err.message}`, true); }
}

export async function checkComfy() {
  const el = $("#comfyStatus");
  try {
    await api("api/models");
    el.textContent = "ComfyUI 已连接"; el.className = "pill status ok";
  } catch (e) {
    el.textContent = "ComfyUI 未连接"; el.className = "pill status bad";
  }
}

export function bindSettings() {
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
  $("#cfgSparse").addEventListener("change", syncSparseControls);
  $("#cfgUnet").addEventListener("change", renderModelSettings);
  $("#openSettings").addEventListener("click", () => openSettings());
  $("#activeModel").addEventListener("click", () => openSettings());
  $("#rewriteHintBtn").addEventListener("click", () => openSettings("gemini"));
  $("#settings").addEventListener("submit", async e => {
    const button = $("#saveSettings");
    if (e.submitter !== button) return;
    e.preventDefault();
    if (button.disabled) return;
    button.disabled = true;
    button.textContent = "保存中…";
    try { await saveSettings(); }
    catch (err) { toast(err.message, true); }
    finally { button.disabled = false; button.textContent = "保存"; }
  });
  $("#refreshModels").addEventListener("click", async e => {
    const button = e.currentTarget;
    button.disabled = true;
    try { await refreshModels(true); }
    finally { button.disabled = false; }
  });
}
