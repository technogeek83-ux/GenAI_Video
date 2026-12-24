import { $, el, api, timeAgo, media, toast } from "./util.js";
import { state, video } from "./state.js";
import { loadStatus, updateAll } from "./board.js";
import { openViewer } from "./shot.js";

async function loadLibrary() {
  try {
    state.library = (await api("GET", "/api/library")).items;
    renderLibrary();
  } catch (error) { toast(error.message, "error"); }
}

function renderLibrary() {
  const items = state.library || [];
  const select = $("#folderFilter");
  const folders = [...new Map(items.map((i) => [i.folder, i.title])).entries()];
  select.replaceChildren(el("option", { value: "" }, "All folders"), ...folders.map(([folder, title]) => el("option", { value: folder }, folder ? title : "(loose files)")));
  select.value = folders.some(([folder]) => folder === state.folder) ? state.folder : "";
  state.folder = select.value;
  const shown = items.filter((i) => (state.filter === "all" || i.kind === state.filter) && (!state.folder || i.folder === state.folder));
  const grid = $("#libraryGrid");
  grid.replaceChildren();
  $("#libraryEmpty").hidden = shown.length > 0;
  for (const item of shown) {
    const thumb = item.kind === "video"
      ? el("video", { src: media(item.path) + "#t=0.1", preload: "metadata", muted: true, "aria-hidden": "true" })
      : el("img", { src: media(item.path), alt: "", loading: "lazy" });
    const tile = el("button", { class: "tile", "aria-label": `Open ${item.name}` },
      el("span", { class: "tile-media", style: null }, thumb), el("span", { class: "kind" }, item.kind === "video" ? "Video" : "Image"),
      el("span", { class: "tile-meta" }, `${item.title} · ${timeAgo(item.mtime)}`));
    tile.addEventListener("click", () => openViewer(item));
    grid.append(tile);
  }
}

function renderSettings() {
  const key = $("#keyLine");
  key.replaceChildren(state.status.has_key
    ? el("span", { class: "chip ok" }, "API key found")
    : el("span", { class: "chip bad" }, "No API key"));
  if (!state.status.has_key) key.append(" Add ", el("code", {}, "AGNES_API_KEY=sk-..."), " to the .env file in the project folder, or restart the studio with start_studio.bat and paste it when asked.");
  $("#folderLine").textContent = "Your work is saved in: " + (state.status.output || "the output folder");
  $("#ffmpegLine").textContent = state.status.ffmpeg
    ? "ffmpeg found: “Export cut” can join your takes."
    : "ffmpeg not found: install it to enable “Export cut”.";
}

function showView(name) {
  state.view = name;
  for (const [view, id] of [["studio", "#viewStudio"], ["library", "#viewLibrary"], ["settings", "#viewSettings"]]) $(id).hidden = view !== name;
  document.querySelectorAll(".tab").forEach((tab) => {
    if (tab.dataset.view === name) tab.setAttribute("aria-current", "page"); else tab.removeAttribute("aria-current");
  });
  if (name === "library") loadLibrary();
  if (name === "settings") { loadStatus().then(renderSettings); }
  if (name === "studio") updateAll();
}

export { loadLibrary, renderLibrary, renderSettings, showView };
