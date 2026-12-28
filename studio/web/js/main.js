import { $, el, api, store, toast } from "./util.js";
import { RATIO_NAMES, state } from "./state.js";
import { saving, dirty, syncProject } from "./save.js";
import { uploadReference } from "./refs.js";
import { loadStatus, loadProjects, openProject, renderWorkspace, openNewDialog, createProject } from "./board.js";
import { handleJobs, pollLoop } from "./jobs.js";
import { renderLibrary, showView } from "./library.js";

function bindGlobal() {
  document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => showView(tab.dataset.view)));
  $("#newProject").addEventListener("click", openNewDialog);
  $("#jobsButton").addEventListener("click", () => {
    state.trayOpen = !state.trayOpen;
    $("#jobTray").hidden = !state.trayOpen;
    $("#jobsButton").setAttribute("aria-expanded", String(state.trayOpen));
  });
  $("#closeTray").addEventListener("click", () => $("#jobsButton").click());
  // Tab in an empty box that has a suggestion (data-suggest) types the suggestion in, the way
  // an editor accepts autocomplete. With text in the box, Tab moves on as usual.
  document.addEventListener("keydown", (event) => {
    const box = event.target;
    if (event.key !== "Tab" || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
    if (!box.matches || !box.matches("input[data-suggest], textarea[data-suggest]") || box.value !== "" || box.readOnly || box.disabled) return;
    event.preventDefault();
    box.value = box.dataset.suggest.slice(0, box.maxLength > 0 ? box.maxLength : undefined);
    box.setSelectionRange(box.value.length, box.value.length);
    box.dispatchEvent(new Event("input", { bubbles: true }));
  }, true);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && state.trayOpen && !document.querySelector("dialog[open]")) $("#jobsButton").click();
  });
  for (const ratio of Object.keys(RATIO_NAMES)) $("#newRatio").append(el("option", { value: ratio }, RATIO_NAMES[ratio]));
  $("#newDialog").addEventListener("close", () => { if ($("#newDialog").returnValue === "ok") createProject(); });
  $("#newCancel").addEventListener("click", () => $("#newDialog").close());
  $("#refClose").addEventListener("click", () => $("#refDialog").close());
  $("#refFile").addEventListener("change", (event) => uploadReference(event.target.files[0]));
  const zone = $("#dropZone");
  for (const type of ["dragenter", "dragover"]) zone.addEventListener(type, (event) => { event.preventDefault(); zone.classList.add("over"); });
  for (const type of ["dragleave", "drop"]) zone.addEventListener(type, () => zone.classList.remove("over"));
  zone.addEventListener("drop", (event) => { event.preventDefault(); uploadReference(event.dataTransfer.files[0]); });
  $("#viewerClose").addEventListener("click", () => $("#viewer").close());
  $("#viewer").addEventListener("close", () => $("#viewerMedia").replaceChildren());
  document.querySelectorAll("[data-filter]").forEach((chip) => chip.addEventListener("click", () => {
    state.filter = chip.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((c) => c.setAttribute("aria-pressed", String(c === chip)));
    renderLibrary();
  }));
  $("#folderFilter").addEventListener("change", (event) => { state.folder = event.target.value; renderLibrary(); });
  // Coming back to this window: pick up what another window changed meanwhile.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.project && !dirty && !saving) syncProject().catch(() => {});
  });
  $("#testConnection").addEventListener("click", async () => {
    const result = $("#testResult");
    result.textContent = "Testing…";
    try {
      const data = await api("POST", "/api/test", {});
      result.textContent = data.message;
      result.className = "line " + (data.ok ? "" : "error");
    } catch (error) { result.textContent = error.message; }
  });
}

async function init() {
  bindGlobal();
  await Promise.all([loadStatus(), loadProjects()]);
  try { handleJobs((await api("GET", "/api/jobs")).jobs, true); } catch { /* none yet */ }
  const last = store.get("studio.project");
  const pick = state.projects.find((p) => p.id === last) || state.projects[0];
  if (pick) await openProject(pick.id); else renderWorkspace();
  pollLoop();
}

init().catch((error) => toast(error.message, "error"));
