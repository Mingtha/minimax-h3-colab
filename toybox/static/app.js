import { $, state, toast, loadPrefs, syncSegs, bindDriveSync } from "./js/state.js";
import { bindLibrary, loadLibrary } from "./js/library.js";
import { addToTray, removeFromTray, renderTray, renderSlots, setTop, bindComposer } from "./js/composer.js";
import { bindJobs, loadJobs } from "./js/jobs.js";
import { bindAgent, loadRuns, startAgent } from "./js/agent.js";
import { bindSettings, checkComfy, loadConfig, updateFastHint } from "./js/settings.js";

async function init() {
  const library = { addToTray, removeFromTray, renderTray, renderSlots };
  bindLibrary(library);
  bindComposer({ startAgent, loadJobs });
  bindJobs();
  bindAgent({ refreshLibrary: () => loadLibrary(library) });
  bindSettings();
  bindDriveSync();
  $("#topTabs").addEventListener("click", e => {
    const button = e.target.closest("[data-top]");
    if (button && !button.disabled) loadRuns();
  });

  try {
    await loadConfig();
  } catch (e) { toast(e.message, true); }
  loadPrefs(state.config?.ui_prefs);
  syncSegs();
  updateFastHint();
  setTop(state.top);
  if (state.top === "agent") loadRuns();

  loadLibrary(library).catch(e => toast(e.message, true));
  loadJobs();
  checkComfy();
  setInterval(checkComfy, 30000);
}

init();
