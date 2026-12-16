import { $, state, api, toast, esc, assetById, thumbStyle, KIND_LABEL, KIND_ICON, PICTURE_TRAY } from "./state.js";

export async function loadLibrary({ renderTray, renderSlots }) {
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

export function renderLibrary() {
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

export function bindLibrary({ addToTray, removeFromTray, renderSlots, renderTray }) {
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
      try {
        await api("api/library/delete", { id });
        const i = state.tray.findIndex(t => t.id === id);
        if (i >= 0) removeFromTray(i);
        await loadLibrary({ renderTray, renderSlots });
      } catch (err) { toast(err.message, true); }
    }
  });
}
