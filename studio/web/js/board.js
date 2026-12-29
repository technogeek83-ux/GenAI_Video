import { $, el, icon, api, store, timeAgo, fmtRuntime, plural, newId, media, toast, confirmDialog, growToFit, fill } from "./util.js";
import { RATIO_NAMES, MODELS, MAX_PHOTOS, MAX_SOUNDS, FREE_STILL_PHOTOS, state, activeJob, video, shotsOf, allShots, sceneOf, lengthOf, runtimeOf, shotStage, emptyScene, hasWork } from "./state.js";
import { setSaveState, markDirty, flushSave } from "./save.js";
import { castTarget, placeTarget, countKind, listFull, renderRefList, renderCastRefs, openRefDialog } from "./refs.js";
import { makeCard, updateCard, addShot } from "./shot.js";
import { startJob, onWriteVideo, onWriteScene, makeStills, animateAll } from "./jobs.js";

let ws = null; // references into the open project's page

async function loadStatus() {
  try { state.status = await api("GET", "/api/status"); } catch { state.status = {}; }
  const chip = $("#keyChip");
  chip.hidden = false;
  chip.textContent = state.status.has_key ? "API key found" : "No API key";
  chip.className = "chip " + (state.status.has_key ? "ok" : "bad");
}

async function loadProjects() {
  state.projects = (await api("GET", "/api/projects")).projects;
  renderProjectList();
}

function renderProjectList() {
  const list = $("#projectList");
  list.replaceChildren();
  if (!state.projects.length) list.append(el("li", { class: "hint" }, "No projects yet."));
  for (const p of state.projects) {
    const thumb = el("span", { class: "project-thumb" }, p.thumb ? el("img", { src: media(p.thumb), alt: "", loading: "lazy" }) : icon("film"));
    const sub = (p.videos > 1 ? `${plural(p.videos, "video")} · ` : "") + `${plural(p.shots, "shot")} · ${timeAgo(p.updated)}`;
    const button = el("button", { class: "project-item", "aria-current": String(!!state.project && state.project.id === p.id) },
      thumb,
      el("span", { class: "project-text" },
        el("span", { class: "project-name" }, p.title), el("br"),
        el("span", { class: "project-sub" }, sub)));
    button.addEventListener("click", () => openProject(p.id));
    list.append(el("li", {}, button));
  }
}

async function openProject(id) {
  await flushSave();
  try {
    state.project = await api("GET", "/api/projects/" + id);
  } catch (error) {
    toast(error.message, "error");
    return;
  }
  store.set("studio.project", id);
  const lastVideo = store.get("studio.video." + id);
  state.videoId = state.project.videos.some((v) => v.id === lastVideo) ? lastVideo : state.project.videos[0].id;
  renderWorkspace();
  renderProjectList();
}

function options(select, pairs) {
  select.replaceChildren(...pairs.map(([value, label]) => el("option", { value }, label)));
}

function renderWorkspace() {
  const root = $("#workspace");
  root.replaceChildren();
  ws = null;
  if (!state.project) {
    const welcome = $("#tplEmpty").content.cloneNode(true);
    $(".start", welcome).addEventListener("click", openNewDialog);
    root.append(welcome);
    return;
  }
  const p = state.project;
  const node = $("#tplProject").content.cloneNode(true);
  ws = { root: $(".project", node), cards: new Map(), scenes: new Map() };
  const q = (selector) => $(selector, node);
  Object.assign(ws, {
    title: q(".title-input"), saveState: q(".save-state"), bible: q(".bible"), model: q(".model"),
    character: q(".character-input"), outfit: q(".outfit-input"), style: q(".style-input"),
    castRefs: q(".cast-refs"), chooseRef: q(".choose-ref"), makeSheet: q(".make-sheet"), videoTabs: q(".video-tabs"),
    cutTitle: q(".cut-title"), runtime: q(".runtime"), ratio: q(".ratio"), seconds: q(".seconds"),
    timeline: q(".timeline"), writer: q(".writer"), idea: q(".idea-input"), sceneCount: q(".scene-count"),
    count: q(".count-input"), write: q(".write-shots"), scenesBox: q(".scenes"), empty: q(".empty-board"),
    allStills: q(".all-stills"), allVideos: q(".all-videos"), roughCut: q(".rough-cut"), exportMovie: q(".export-movie"),
    music: q(".music"), tempo: q(".tempo"), tap: q(".tap"), beats: q(".beats"), fitBars: q(".fit-bars"), deleteVideo: q(".delete-video"),
  });

  // Project bible
  ws.title.value = p.title;
  options(ws.model, MODELS.map((m) => [m, m.replace("agnes-", "")]));
  ws.model.value = p.settings.image_model;
  ws.character.value = p.story.character;
  ws.outfit.value = p.story.outfit;
  ws.style.value = p.story.style;
  ws.bible.open = !allShots(p).length && !p.story.character.trim();
  setSaveState(allShots(p).length ? "All changes saved" : "");
  ws.title.addEventListener("input", () => { p.title = ws.title.value; markDirty(); });
  ws.model.addEventListener("change", () => { p.settings.image_model = ws.model.value; markDirty(); });
  for (const [field, input] of [["character", ws.character], ["outfit", ws.outfit], ["style", ws.style]]) {
    input.addEventListener("input", () => { p.story[field] = input.value; markDirty(); updateAll(); });
  }
  ws.chooseRef.addEventListener("click", () => openRefDialog(castTarget()));
  ws.makeSheet.addEventListener("click", () => startJob(`/api/projects/${state.project.id}/sheet`, {}));

  // The current video
  options(ws.ratio, Object.entries(RATIO_NAMES));
  options(ws.seconds, Array.from({ length: 9 }, (_, i) => [String(i + 4), `${i + 4} seconds`]));
  ws.cutTitle.addEventListener("input", () => { video().title = ws.cutTitle.value; markDirty(); renderVideoTabs(); });
  ws.ratio.addEventListener("change", () => {
    const v = video();
    v.ratio = ws.ratio.value;
    applyRatio();
    markDirty();
    renderVideoTabs();
    if (shotsOf(v).some((s) => s.stills.length || s.videos.length)) toast("New stills and videos will use this shape. Existing ones keep theirs.");
  });
  ws.seconds.addEventListener("change", () => { video().seconds = Number(ws.seconds.value); markDirty(); updateAll(); });
  ws.idea.addEventListener("input", () => { video().idea = ws.idea.value; markDirty(); });
  ws.write.addEventListener("click", onWriteVideo);
  ws.allStills.addEventListener("click", () => makeStills(shotsOf(video())));
  ws.allVideos.addEventListener("click", animateAll);
  ws.exportMovie.addEventListener("click", () => startJob(`/api/projects/${p.id}/videos/${video().id}/export`, {}));
  ws.roughCut.addEventListener("click", () => startJob(`/api/projects/${p.id}/videos/${video().id}/animatic`, {}));
  options(ws.beats, [2, 3, 4, 5, 6, 7, 8, 12].map((n) => [String(n), String(n)]));
  ws.beats.addEventListener("change", () => { video().beats_per_bar = Number(ws.beats.value); markDirty(); updateAll(); });
  ws.music.addEventListener("focus", () => loadMusic());
  ws.music.addEventListener("change", () => { video().music = ws.music.value || null; markDirty(); });
  ws.tempo.addEventListener("change", () => {
    const value = ws.tempo.value.trim(), tempo = value === "" ? null : Number(value);
    if (tempo !== null && !(tempo >= 40 && tempo <= 240)) { toast("A tempo is 40 to 240 beats a minute, or empty.", "error"); ws.tempo.value = video().tempo ?? ""; return; }
    video().tempo = tempo;
    markDirty();
    updateAll();
  });
  ws.tap.addEventListener("click", tapTempo);
  ws.fitBars.addEventListener("click", fitToBars);
  ws.deleteVideo.addEventListener("click", deleteVideo);
  q(".new-video").addEventListener("click", addVideo);
  q(".add-scene").addEventListener("click", addScene);
  q(".open-folder").addEventListener("click", async () => {
    try { await api("POST", `/api/projects/${p.id}/open-folder`, {}); } catch (error) { toast(error.message, "error"); }
  });
  q(".delete-project").addEventListener("click", deleteProject);

  root.append(node);
  renderCastRefs();
  renderCut();
}

function applyRatio() {
  const [w, h] = video().ratio.split(":").map(Number);
  ws.root.style.setProperty("--ratio", `${w} / ${h}`);
  ws.root.style.setProperty("--stage-max", (w >= h ? 440 : Math.round((440 * w) / h)) + "px");
}

function renderVideoTabs() {
  const p = state.project;
  const key = JSON.stringify([video().id, p.videos.map((v) => [v.id, v.title, v.ratio, runtimeOf(v, shotsOf(v))])]);
  if (ws.videoTabs.dataset.key === key) return;
  ws.videoTabs.dataset.key = key;
  ws.videoTabs.replaceChildren(...p.videos.map((v) => {
    const shots = shotsOf(v);
    const tab = el("button", { class: "video-tab", role: "tab", "aria-selected": String(v.id === video().id) },
      el("span", { class: "video-tab-name" }, v.title || "Untitled video"),
      el("span", { class: "video-tab-sub" }, `${v.ratio} · ${fmtRuntime(runtimeOf(v, shots))}`));
    tab.addEventListener("click", () => switchVideo(v.id));
    return tab;
  }));
}

function switchVideo(id) {
  state.videoId = id;
  store.set("studio.video." + state.project.id, id);
  renderCut();
}

// Everything that belongs to the current video: its fields, then its scenes and shots.

function renderCut() {
  const v = video();
  ws.cutTitle.value = v.title;
  ws.ratio.value = v.ratio;
  ws.seconds.value = String(v.seconds);
  ws.tempo.value = v.tempo ?? "";
  ws.beats.value = String(v.beats_per_bar || 4);
  loadMusic();
  ws.idea.value = v.idea;
  ws.writer.open = !shotsOf(v).length;
  ws.deleteVideo.hidden = state.project.videos.length < 2;
  applyRatio();
  renderVideoTabs();
  renderScenes();
}

function renderScenes() {
  const v = video();
  const wantedScenes = new Set(v.scenes.map((c) => c.id));
  const wantedShots = new Set(shotsOf(v).map((s) => s.id));
  for (const [id, section] of ws.scenes) if (!wantedScenes.has(id)) { section.remove(); ws.scenes.delete(id); }
  for (const [id, card] of ws.cards) if (!wantedShots.has(id)) { card.remove(); ws.cards.delete(id); }
  v.scenes.forEach((scene, index) => {
    let section = ws.scenes.get(scene.id);
    if (!section) { section = makeScene(scene.id); ws.scenes.set(scene.id, section); }
    if (ws.scenesBox.children[index] !== section) ws.scenesBox.insertBefore(section, ws.scenesBox.children[index] || null);
    const box = $(".shots", section);
    scene.shots.forEach((shot, i) => {
      let card = ws.cards.get(shot.id);
      if (!card) { card = makeCard(shot.id); ws.cards.set(shot.id, card); }
      if (box.children[i] !== card) box.insertBefore(card, box.children[i] || null);
    });
  });
  ws.empty.hidden = v.scenes.length > 0;
  updateAll();
}

function makeScene(id) {
  const section = $("#tplScene").content.cloneNode(true).firstElementChild;
  const q = (selector) => $(selector, section);
  q(".scene-heading").addEventListener("input", (event) => { sceneOf(id).heading = event.target.value; markDirty(); updateTimeline(); });
  q(".setting-input").addEventListener("input", (event) => { sceneOf(id).setting = event.target.value; growToFit(event.target); markDirty(); updateAll(); });
  q(".costume-input").addEventListener("input", (event) => { sceneOf(id).outfit = event.target.value; growToFit(event.target); markDirty(); updateAll(); });
  q(".scene-details").addEventListener("toggle", () => updateAll());
  q(".choose-place").addEventListener("click", () => openRefDialog(placeTarget(id)));
  q(".add-shot").addEventListener("click", () => addShot(id));
  q(".write-scene").addEventListener("click", () => onWriteScene(id));
  q(".scene-stills").addEventListener("click", () => makeStills(sceneOf(id).shots));
  q(".move-up").addEventListener("click", () => moveScene(id, -1));
  q(".move-down").addEventListener("click", () => moveScene(id, 1));
  q(".remove-scene").addEventListener("click", () => removeScene(id));
  return section;
}

function updateScene(section, scene, index) {
  const q = (selector) => $(selector, section);
  const v = video();
  const n = index + 1;
  q(".scene-num").textContent = `Scene ${n}`;
  fill(q(".scene-heading"), scene.heading);
  q(".scene-heading").setAttribute("aria-label", `Heading of scene ${n}`);
  q(".scene-time").textContent = `${plural(scene.shots.length, "shot")} · ${fmtRuntime(runtimeOf(v, scene.shots))}`;
  const setting = q(".setting-input"), costume = q(".costume-input");
  fill(setting, scene.setting);
  fill(costume, scene.outfit);
  growToFit(setting);
  growToFit(costume);
  const bits = [scene.setting.trim() ? "setting" : "", scene.outfit.trim() ? "costume change" : "",
    countKind(scene.references, false) ? plural(countKind(scene.references, false), "place photo") : "",
    countKind(scene.references, true) ? plural(countKind(scene.references, true), "sound") : ""].filter(Boolean);
  q(".scene-summary").textContent = bits.length ? "· " + bits.join(", ") : "· none yet";
  const castPhotos = countKind(state.project.references, false);
  const room = FREE_STILL_PHOTOS - castPhotos;
  const key = JSON.stringify([scene.references, room]);
  if (q(".place-refs").dataset.key !== key) {
    q(".place-refs").dataset.key = key;
    renderRefList(q(".place-refs"), scene.references, updateAll);
  }
  q(".ref-room").textContent = (room > 0
    ? `A still uses ${FREE_STILL_PHOTOS} photos for free. The cast uses ${castPhotos}, so up to ${room} place photo${room === 1 ? "" : "s"} go into stills.`
    : `A still uses ${FREE_STILL_PHOTOS} photos for free, and the cast already fills them, so place photos are not in stills.`)
    + ` A video from references uses up to ${MAX_PHOTOS} photos and ${MAX_SOUNDS} sounds.`;
  q(".ref-room").classList.toggle("error", false);
  q(".choose-place").disabled = listFull(scene.references);
  const up = q(".move-up"), down = q(".move-down");
  up.disabled = index === 0;
  down.disabled = index === v.scenes.length - 1;
  up.setAttribute("aria-label", `Move scene ${n} up`);
  down.setAttribute("aria-label", `Move scene ${n} down`);
  q(".remove-scene").setAttribute("aria-label", `Remove scene ${n}`);
  const writing = activeJob(scene.id, "write");
  const write = q(".write-scene");
  write.disabled = !!writing;
  write.replaceChildren(writing ? el("span", { class: "spinner" }) : icon("sparkle"), writing ? "Writing…" : "Write shots");
  q(".scene-stills").disabled = !scene.shots.some((s) => s.prompt.trim() && !s.stills.length);
}

function addScene() {
  const v = video();
  const scene = emptyScene({ heading: `Scene ${v.scenes.length + 1}` });
  v.scenes.push(scene);
  renderScenes();
  markDirty();
  const section = ws.scenes.get(scene.id);
  section.scrollIntoView({ block: "start", behavior: "smooth" });
  $(".scene-heading", section).select();
}

function moveScene(id, delta) {
  const scenes = video().scenes;
  const from = scenes.findIndex((c) => c.id === id);
  const to = from + delta;
  if (to < 0 || to >= scenes.length) return;
  [scenes[from], scenes[to]] = [scenes[to], scenes[from]];
  renderScenes();
  markDirty();
}

async function removeScene(id) {
  const scene = sceneOf(id);
  if (hasWork(scene.shots) || scene.setting.trim()) {
    const sure = await confirmDialog({
      title: `Remove "${scene.heading || "this scene"}"?`,
      body: `Its ${plural(scene.shots.length, "shot")} leave the storyboard. Any images and videos stay in the Library.`,
      ok: "Remove scene", danger: true,
    });
    if (!sure) return;
  }
  video().scenes = video().scenes.filter((c) => c.id !== id);
  renderScenes();
  markDirty();
}

function addVideo() {
  const p = state.project;
  const v = {
    id: newId("v"), title: `Video ${p.videos.length + 1}`, idea: video().idea, ratio: video().ratio, seconds: video().seconds,
    scenes: [emptyScene({ heading: "Scene 1" })],
  };
  p.videos.push(v);
  markDirty();
  switchVideo(v.id);
  ws.cutTitle.select();
  toast("New video added. It shares the project bible; give it its own shape and scenes.");
}

async function deleteVideo() {
  const p = state.project;
  const v = video();
  if (p.videos.length < 2) return;
  const sure = await confirmDialog({
    title: `Delete "${v.title}"?`,
    body: `Its ${plural(v.scenes.length, "scene")} and ${plural(shotsOf(v).length, "shot")} leave the project. Any images and videos stay in the Library.`,
    ok: "Delete video", danger: true,
  });
  if (!sure) return;
  p.videos = p.videos.filter((x) => x.id !== v.id);
  markDirty();
  switchVideo(p.videos[0].id);
}

function updateTimeline() {
  if (!ws) return;
  const v = video();
  const key = JSON.stringify(v.scenes.map((c) => [c.id, c.heading, c.shots.map((s) => [s.id, lengthOf(v, s),
    s.stills.length ? s.stills[s.chosen ?? s.stills.length - 1].file : "", s.videos.length, !!s.pending, !!activeJob(s.id), shotStage(s)])]).concat([[v.tempo, v.beats_per_bar]]));
  if (ws.timeline.dataset.key === key) return;
  ws.timeline.dataset.key = key;
  const total = runtimeOf(v, shotsOf(v));
  ws.timeline.hidden = !total;
  ws.timeline.replaceChildren(...v.scenes.filter((c) => c.shots.length).map((scene) => {
    const n = v.scenes.indexOf(scene) + 1;
    const group = el("div", { class: "tl-scene", style: null },
      el("span", { class: "tl-label" }, `${n}${scene.heading ? " · " + scene.heading : ""}`));
    group.style.setProperty("flex-grow", String(runtimeOf(v, scene.shots)));
    const row = el("div", { class: "tl-shots" });
    scene.shots.forEach((shot, i) => {
      const still = shot.stills.length ? shot.stills[shot.chosen ?? shot.stills.length - 1].file : null;
      const stage = shotStage(shot);
      const status = activeJob(shot.id) || shot.pending ? "busy" : { approved: "done approved", take: "done", ready: "still ready", still: "still", empty: "empty" }[stage];
      const words = activeJob(shot.id) || shot.pending ? "being made"
        : { approved: "take approved", take: "take to review", ready: "still approved, ready to animate", still: "still to review", empty: "nothing yet" }[stage];
      const bars = barsOf(v, shot);
      const barWords = bars.words ? ` · ${bars.words}${bars.off ? ", off the beat" : ""}` : "";
      const tile = el("button", { class: "tl-shot " + status + (bars.off ? " off-beat" : ""), title: `Shot ${n}.${i + 1} · ${lengthOf(v, shot)}s${barWords} · ${words}`, "aria-label": `Shot ${n}.${i + 1}, ${lengthOf(v, shot)} seconds${barWords}, ${words}` },
        still ? el("img", { src: media(still), alt: "", loading: "lazy" }) : null,
        bars.words ? el("span", { class: "tl-bars" }, bars.words) : null,
        el("span", { class: "tl-dot" }));
      tile.style.setProperty("flex-grow", String(lengthOf(v, shot)));
      tile.addEventListener("click", () => {
        const card = ws.cards.get(shot.id);
        if (card) { card.scrollIntoView({ block: "center", behavior: "smooth" }); card.classList.add("flash"); setTimeout(() => card.classList.remove("flash"), 1200); }
      });
      row.append(tile);
    });
    group.append(row);
    return group;
  }));
}

function updateAll() {
  if (!ws) return;
  const v = video();
  v.scenes.forEach((scene, index) => {
    const section = ws.scenes.get(scene.id);
    if (section) updateScene(section, scene, index);
    scene.shots.forEach((shot, i) => {
      const card = ws.cards.get(shot.id);
      if (card) updateCard(card, scene, shot, index, i);
    });
  });
  const shots = shotsOf(v);
  ws.runtime.textContent = `${plural(v.scenes.length, "scene")} · ${plural(shots.length, "shot")} · ${fmtRuntime(runtimeOf(v, shots))}`;
  updateTimeline();
  updateBoardButtons();
  renderVideoTabs();
}

function updateBoardButtons() {
  const v = video();
  const shots = shotsOf(v);
  const writing = activeJob(v.id, "write");
  ws.write.disabled = !!writing;
  ws.write.replaceChildren(writing ? el("span", { class: "spinner" }) : icon("sparkle"), writing ? "Writing scenes…" : "Write scenes");
  ws.allStills.disabled = !shots.length;
  ws.allVideos.disabled = !shots.length;
  ws.exportMovie.hidden = !(state.status.ffmpeg && shots.some((s) => s.videos.length));
  ws.roughCut.hidden = !(state.status.ffmpeg && shots.length);
  ws.roughCut.disabled = !!activeJob(v.id, "animatic");
  ws.fitBars.disabled = !v.tempo || !shots.length;
  ws.exportMovie.disabled = !!activeJob(v.id, "export");
}

// ---- music and bars -------------------------------------------------------------

const barSeconds = (v) => (v.tempo ? (60 / v.tempo) * (v.beats_per_bar || 4) : null);

// "2 bars", or "1.5 bars" when a shot is off the beat; "" without a tempo.
function barsOf(v, shot) {
  const bar = barSeconds(v);
  if (!bar) return { words: "", off: false };
  const bars = lengthOf(v, shot) / bar, whole = Math.round(bars);
  const off = Math.abs(bars - whole) * bar > 0.15 || whole === 0;
  return { words: `${off ? bars.toFixed(1) : whole} bar${!off && whole === 1 ? "" : "s"}`, off };
}

// The music list: sound files in the reference library, plus the one chosen if it lives elsewhere.
async function loadMusic() {
  const v = video();
  let sounds = [];
  try { sounds = (await api("GET", "/api/references")).filter((r) => r.kind === "sound").map((r) => r.path); } catch { /* keep what is chosen */ }
  if (v.music && !sounds.includes(v.music)) sounds.unshift(v.music);
  const key = JSON.stringify(sounds);
  if (ws.music.dataset.key !== key) {
    ws.music.dataset.key = key;
    options(ws.music, [["", sounds.length ? "None" : "None (add a sound under Add)"], ...sounds.map((f) => [f, f.split("/").pop()])]);
  }
  ws.music.value = video().music || "";
}

let taps = [];
function tapTempo() {
  const now = performance.now();
  if (taps.length && now - taps[taps.length - 1] > 2000) taps = []; // a pause starts over
  taps.push(now);
  taps = taps.slice(-8);
  if (taps.length < 4) { toast(`Keep tapping in time: ${4 - taps.length} more.`); return; }
  const gap = (taps[taps.length - 1] - taps[0]) / (taps.length - 1);
  const tempo = Math.round((60000 / gap) * 10) / 10;
  if (tempo < 40 || tempo > 240) { toast("That's outside 40 to 240 beats a minute. Tap again.", "error"); taps = []; return; }
  video().tempo = tempo;
  ws.tempo.value = tempo;
  markDirty();
  updateAll();
}

// Each shot snaps to the whole bar count nearest its length, then to the whole second (4 to 12)
// nearest that. A shot that already lands on the beat keeps its length.
function fitTarget(now, bar) {
  let bars = Math.max(1, Math.round(now / bar));
  while (bars > 1 && bars * bar > 12.5) bars--;
  while (bars * bar < 3.5) bars++;
  return Math.min(12, Math.max(4, Math.round(bars * bar)));
}

function fitToBars() {
  const v = video(), bar = barSeconds(v);
  if (!bar) { toast("Set the tempo first.", "error"); return; }
  let changed = 0;
  for (const shot of shotsOf(v)) {
    const now = lengthOf(v, shot), best = fitTarget(now, bar);
    if (best !== now) { shot.seconds = best === v.seconds ? null : best; changed++; }
  }
  markDirty();
  updateAll();
  toast(changed ? `${changed} shot length${changed === 1 ? "" : "s"} changed to fit the bars.` : "Every shot already fits the bars as closely as whole seconds allow.");
}

function openNewDialog() {
  $("#newName").value = "";
  $("#newRatio").value = "16:9";
  $("#newDialog").returnValue = "";
  $("#newDialog").showModal();
  $("#newName").focus();
}

async function createProject() {
  try {
    const project = await api("POST", "/api/projects", { title: $("#newName").value, ratio: $("#newRatio").value });
    await loadProjects();
    await openProject(project.id);
    if (ws) ws.character.focus();
  } catch (error) { toast(error.message, "error"); }
}

async function deleteProject() {
  const p = state.project;
  const sure = await confirmDialog({
    title: `Delete "${p.title}"?`,
    body: "The project moves to the _trash folder inside output, so you can still get its files back.",
    ok: "Delete project", danger: true,
  });
  if (!sure) return;
  try {
    await flushSave();
    await api("DELETE", "/api/projects/" + p.id);
    state.project = null;
    await loadProjects();
    if (state.projects.length) await openProject(state.projects[0].id); else renderWorkspace();
    renderProjectList();
  } catch (error) { toast(error.message, "error"); }
}

export { ws, loadStatus, loadProjects, renderProjectList, openProject, options, renderWorkspace, applyRatio, renderVideoTabs, switchVideo, renderCut, renderScenes, makeScene, updateScene, addScene, moveScene, removeScene, addVideo, deleteVideo, updateTimeline, updateAll, updateBoardButtons, openNewDialog, createProject, deleteProject };
