import { $, state, api, uploadWithProgress, pollDriveSync, toast, chooseDialog, esc, assetById, thumbStyle, KIND_LABEL, KIND_ICON, PICTURE_TRAY } from "./state.js";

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
const selected = new Set();
let selecting = false;
let bulkBusy = false;

function renderCrumbs() {
  const cur = state.folders.find(f => f.id === state.folder);
  $("#crumbs").innerHTML = `<span class="crumb ${cur ? "" : "cur"}" data-crumb="root" title="把素材拖到这里可以移出文件夹">🧸 全部素材</span>` +
    (cur ? ` › <span class="crumb cur">📁 ${esc(cur.name)}</span>
      <div class="crumb-actions">
        <button class="pill small" data-fact="rename">改名</button>
        <button class="pill small" data-fact="delete">删除文件夹</button>
      </div>` : "");
}

function filteredAssets() {
  const query = $("#libSearch").value.trim().toLowerCase();
  return state.library.filter(a => (query && !state.folder || folderOf(a) === state.folder) && (state.libKind === "all" || a.kind === state.libKind) &&
    (!query || a.name.toLowerCase().includes(query)));
}

function renderBulk(hasItems) {
  $("#libBulkBar").hidden = !selecting;
  $("#btnLibSelect").classList.toggle("active", selecting);
  for (const id of selected) if (!assetById(id)) selected.delete(id);
  $("#libSelected").textContent = selected.size;
  $("#libSelectAll").disabled = !hasItems || bulkBusy;
  $("#libMoveSelected").disabled = $("#libDeleteSelected").disabled = !selected.size || bulkBusy;
  const folder = $("#bulkFolder");
  const value = folder.value;
  const options = `<option value="">全部素材</option>` +
    state.folders.map(f => `<option value="${esc(f.id)}">${esc(f.name)}</option>`).join("");
  if (folder.dataset.options !== options) {
    folder.innerHTML = options;
    folder.dataset.options = options;
    folder.value = state.folders.some(f => f.id === value) ? value : "";
  }
}

export function renderLibrary() {
  renderCrumbs();
  const items = filteredAssets();
  renderBulk(items.length > 0);
  const searching = Boolean($("#libSearch").value.trim());
  const folders = state.folder || searching ? [] : state.folders.map(f => {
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
    const checked = selected.has(a.id);
    return `<div class="card ${inTray || slot ? "in-tray" : ""} ${checked ? "selected" : ""}" data-id="${a.id}" draggable="${!selecting}">
      <span class="kind ${a.kind}">${KIND_LABEL[a.kind]}</span>${slot ? `<span class="badge-on">${slot}</span>` : ""}
      <button class="thumb" type="button" data-preview aria-label="${esc((selecting ? "选择 " : "预览 ") + a.name)}" ${selecting ? `aria-pressed="${checked}"` : ""} ${thumbStyle(a)}>${a.thumb ? "" : KIND_ICON[a.kind]}</button>
      <div class="meta" title="${esc(a.name)}">${esc(a.name)}${extra}</div>
      <div class="card-actions">${cardActions(a)}</div></div>`;
  });
  $("#libGrid").innerHTML = folders.concat(cards).join("") ||
    `<div class="hint">${searching ? "没有符合搜索的素材" : state.folder ? "文件夹里没有此类素材" : "这里没有此类素材"}</div>`;
}

async function moveAssets(ids, folder) {
  state.library = await api("api/library/move", { ids, folder });
  renderLibrary();
  pollDriveSync(true);
  const f = state.folders.find(x => x.id === folder);
  toast(f ? `放进「${f.name}」了 📁` : "移到全部素材了");
}

async function folderAction(body) {
  state.folders = await api("api/folders", body);
  renderLibrary();
  pollDriveSync(true);
}

async function uploadFiles(files, folder) {
  if (!files.length) return;
  const failures = [];
  const status = $("#uploadStatus");
  const totalBytes = files.reduce((sum, f) => sum + Math.max(1, f.size || 0), 0);
  const loadedBytes = new Array(files.length).fill(0);
  let finished = 0;
  let nextIndex = 0;
  status.hidden = false;

  const updateStatus = currentName => {
    const doneBytes = loadedBytes.reduce((sum, n) => sum + n, 0);
    const pct = Math.min(99, Math.round((doneBytes / totalBytes) * 100));
    const suffix = files.length === 1 && currentName ? `：${currentName}` : "";
    status.textContent = `上传中 ${Math.min(finished + 1, files.length)} / ${files.length}（${pct}%）${suffix}`;
  };

  updateStatus(files[0].name);

  async function worker() {
    while (nextIndex < files.length) {
      const idx = nextIndex++;
      const f = files[idx];
      const fTotal = Math.max(1, f.size || 0);
      try {
        const item = await uploadWithProgress(
          "api/upload",
          f,
          {
            "X-Filename": encodeURIComponent(f.name),
            "X-Folder": folder || "",
            "Content-Type": "application/octet-stream",
          },
          (loaded, total) => {
            loadedBytes[idx] = total > 0 ? Math.min(fTotal, Math.round((loaded / total) * fTotal)) : loaded;
            updateStatus(f.name);
          },
        );
        loadedBytes[idx] = fTotal;
        state.library.unshift(item);
        renderLibrary();
        pollDriveSync(true);
      } catch (e) {
        loadedBytes[idx] = fTotal;
        failures.push(`${f.name}：${e.message}`);
      } finally {
        finished += 1;
        updateStatus(f.name);
      }
    }
  }

  const concurrency = Math.min(3, files.length);
  await Promise.all(Array.from({ length: concurrency }, worker));
  status.hidden = true;
  status.textContent = "";
  renderLibrary();
  const success = files.length - failures.length;
  if (failures.length) toast(`已上传 ${success} 个，${failures.length} 个失败\n${failures.join("\n")}`, true);
  else toast(`上传完成：${success} 个 ✨`);
}

function openPreview(item) {
  if (!item) return;
  const media = document.createElement({ image: "img", video: "video", audio: "audio" }[item.kind]);
  if (item.kind === "image") media.alt = item.name;
  else media.controls = media.autoplay = true;
  media.src = `library/${encodeURIComponent(item.file)}`;
  $("#previewMedia").replaceChildren(media);
  $("#previewDialog").showModal();
}

export function bindLibrary({ addToTray, removeFromTray, renderSlots, renderTray }) {
  async function editFolder(action, fid) {
    const folder = state.folders.find(f => f.id === fid);
    if (!folder) return;
    if (action === "rename") {
      const name = prompt("新的文件夹名称", folder.name);
      if (name) await folderAction({ action, id: fid, name });
      return;
    }
    const inside = state.library.filter(a => folderOf(a) === fid);
    const title = `删除文件夹「${folder.name}」`;
    let deleteAssets = false;
    if (inside.length) {
      const choice = await chooseDialog({
        title,
        message: `文件夹里有 ${inside.length} 个素材，请选择处理方式：`,
        actions: [
          { value: "all", label: `🗑 连同 ${inside.length} 个素材一起删除`, cls: "danger" },
          { value: "keep", label: "仅删文件夹（素材移回全部素材）" },
          { value: "cancel", label: "取消" },
        ],
      });
      if (choice === null) return;
      deleteAssets = choice === "all";
    } else if (!confirm(`${title}？`)) {
      return;
    }
    await api("api/folders", { action, id: fid, delete_assets: deleteAssets });
    pollDriveSync(true);
    await loadLibrary({ renderTray, renderSlots });
    toast(deleteAssets ? "已删除文件夹和其中的素材！" : "已删除文件夹");
  }

  let uploads = Promise.resolve();
  function queueUploads(files) {
    const folder = state.folder;
    uploads = uploads.then(() => uploadFiles(files, folder)).catch(err => toast(err.message, true));
  }
  $("#fileInput").addEventListener("change", e => { queueUploads([...e.target.files]); e.target.value = ""; });
  const dz = $("#dropZone");
  const isFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
  for (const ev of ["dragenter", "dragover"]) document.addEventListener(ev, e => { e.preventDefault(); if (isFiles(e)) dz.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) document.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove("over"); });
  document.addEventListener("drop", e => isFiles(e) && e.dataTransfer.files.length && queueUploads([...e.dataTransfer.files]));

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
  $("#crumbs").addEventListener("click", e => {
    if (e.target.dataset.crumb === "root") {
      state.folder = null;
      renderLibrary();
    }
    const action = e.target.dataset.fact;
    if (action) editFolder(action, state.folder).catch(err => toast(err.message, true));
  });
  $("#btnNewFolder").addEventListener("click", () => {
    const name = prompt("文件夹名称（例：第三晚短剧、角色定装）", "新文件夹");
    if (name !== null) folderAction({ action: "create", name }).catch(err => toast(err.message, true));
  });
  $("#libSearch").addEventListener("input", renderLibrary);
  const toggleSelection = () => {
    selecting = !selecting;
    if (!selecting) selected.clear();
    renderLibrary();
  };
  $("#btnLibSelect").addEventListener("click", toggleSelection);
  $("#libSelectDone").addEventListener("click", toggleSelection);
  $("#libSelectAll").addEventListener("click", () => {
    for (const a of filteredAssets()) selected.add(a.id);
    renderLibrary();
  });
  async function applyBulk(action) {
    if (bulkBusy || !selected.size) return;
    const ids = [...selected];
    bulkBusy = true;
    renderLibrary();
    try {
      await action(ids);
      for (const id of ids) selected.delete(id);
    } catch (err) {
      toast(err.message, true);
    } finally {
      bulkBusy = false;
      renderLibrary();
    }
  }
  $("#libMoveSelected").addEventListener("click", () => {
    const folder = $("#bulkFolder").value || null;
    applyBulk(ids => moveAssets(ids, folder));
  });
  $("#libDeleteSelected").addEventListener("click", () => {
    if (!confirm(`确定删除选中的 ${selected.size} 项素材？`)) return;
    applyBulk(async ids => {
      const result = await api("api/library/delete_many", { ids });
      for (let i = state.tray.length - 1; i >= 0; i--) {
        if (ids.includes(state.tray[i].id)) removeFromTray(i);
      }
      await loadLibrary({ renderTray, renderSlots });
      pollDriveSync(true);
      toast(`已删除 ${result.deleted} 项素材`);
    });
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
      if (fact === "open") { state.folder = fid; renderLibrary(); }
      else editFolder(fact, fid).catch(err => toast(err.message, true));
      return;
    }
    const act = e.target.dataset.act;
    const id = e.target.closest(".card")?.dataset.id;
    if (id && selecting && !act) {
      if (bulkBusy) return;
      if (selected.has(id)) selected.delete(id);
      else selected.add(id);
      renderLibrary();
      return;
    }
    if (id && e.target.hasAttribute("data-preview")) {
      openPreview(assetById(id));
      return;
    }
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
        pollDriveSync(true);
      } catch (err) { toast(err.message, true); }
    }
  });
  const preview = $("#previewDialog");
  $("[data-close-preview]", preview).addEventListener("click", () => preview.close());
  preview.addEventListener("click", e => { if (e.target === preview) preview.close(); });
  preview.addEventListener("close", () => {
    const media = $("video, audio", preview);
    if (media) {
      media.pause();
      media.removeAttribute("src");
      media.load();
    }
    $("#previewMedia").replaceChildren();
  });
}
