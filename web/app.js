"use strict";
(() => {
  // ---------- small helpers ----------
  const $ = (selector, root = document) => root.querySelector(selector);
  const NS = "http://www.w3.org/2000/svg";
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function el(tag, attrs = {}, ...kids) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (key === "class") node.className = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (value === true) node.setAttribute(key, "");
      else if (value !== false && value != null) node.setAttribute(key, value);
    }
    for (const kid of kids.flat()) if (kid != null) node.append(kid.nodeType ? kid : document.createTextNode(kid));
    return node;
  }

  function icon(name) {
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(NS, "use");
    use.setAttribute("href", "#i-" + name);
    svg.append(use);
    return svg;
  }

  async function api(method, path, body) {
    const options = { method, headers: {} };
    if (method !== "GET") options.headers["X-Studio"] = "1";
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new Error("Can't reach the studio. Is its window still open?");
    }
    let data = null;
    try { data = await response.json(); } catch { /* no body */ }
    if (!response.ok) {
      const error = new Error((data && data.error) || `Request failed (${response.status})`);
      error.stale = !!(data && data.stale);
      throw error;
    }
    return data;
  }

  const store = {
    get(key) { try { return localStorage.getItem(key); } catch { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch { /* private mode */ } },
  };

  function timeAgo(seconds) {
    const diff = Math.max(0, Math.floor(Date.now() / 1000) - seconds);
    if (diff < 60) return "just now";
    if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
    return `${Math.floor(diff / 86400)} d ago`;
  }
  const fmtSize = (bytes) => (bytes > 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);
  const fmtClock = (seconds) => `${Math.floor(seconds / 60)}m${String(seconds % 60).padStart(2, "0")}s`;
  const fmtRuntime = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  // A running job's clock is counted here, every second, from the time the server says it started.
  const sinceText = (started) => ` · ${fmtClock(Math.max(0, Math.floor(Date.now() / 1000) - started))}`;
  function setWithClock(node, text, job) {
    node.textContent = text.replace(/ \(\d+m\d\ds\)$/, "");  // older servers put a clock in the text
    if (job.started && isActive(job)) node.append(el("span", { "data-since": String(job.started) }, sinceText(job.started)));
  }
  setInterval(() => {
    for (const node of document.querySelectorAll("[data-since]")) node.textContent = sinceText(Number(node.dataset.since));
  }, 1000);
  const newId = (prefix) => prefix + Math.random().toString(36).slice(2, 8).padEnd(3, "0");
  const media = (path) => "/media/" + path.split("/").map(encodeURIComponent).join("/");

  function toast(message, kind = "info", link) {
    const box = $("#toasts");
    const node = el("div", { class: "toast" + (kind === "error" ? " error" : "") }, el("span", {}, message));
    if (link) node.append(el("a", { href: link.href, download: true, style: null }, " ", link.label));
    const close = el("button", { "aria-label": "Dismiss" }, "×");
    close.addEventListener("click", () => node.remove());
    node.append(close);
    box.append(node);
    setTimeout(() => node.remove(), kind === "error" ? 12000 : 6000);
  }

  function confirmDialog({ title, body, ok = "OK", danger = false }) {
    const dialog = $("#confirmDialog");
    $("#confirmTitle").textContent = title;
    $("#confirmBody").textContent = body;
    const button = $("#confirmOk");
    button.textContent = ok;
    button.classList.toggle("danger-text", danger);
    dialog.returnValue = "";
    return new Promise((resolve) => {
      dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), { once: true });
      dialog.showModal();
    });
  }

  // Make a text box as tall as its text (up to a limit), so nothing is hidden behind a scrollbar.
  function growToFit(box) {
    if (!box.offsetParent) return; // not visible yet; measured on the next update
    box.style.setProperty("height", "auto");
    box.style.setProperty("height", Math.min(box.scrollHeight + 2, 260) + "px");
  }

  // Set a field from the project unless the user is typing in it.
  function fill(input, value) {
    if (document.activeElement !== input && input.value !== value) input.value = value;
  }

  // ---------- state ----------
  const RATIO_NAMES = {
    "16:9": "Widescreen 16:9", "9:16": "Vertical 9:16", "4:3": "Classic 4:3",
    "3:4": "Portrait 3:4", "1:1": "Square 1:1", "21:9": "Cinema 21:9",
  };
  const MODELS = ["agnes-image-2.5-flash", "agnes-image-2.1-flash", "agnes-image-2.0-flash"];
  const ROLES = { face: "Face", outfit: "Outfit", place: "Place", style: "Look", other: "Other" };
  const MAX_PHOTOS = 5;  // per reference list, and per video from references
  const MAX_SOUNDS = 3;
  const FREE_STILL_PHOTOS = 3;  // a still's 4th and later reference photos would cost money
  const isSound = (file) => /\.(mp3|wav|m4a)$/i.test(file);
  const VIDEO_MODES = [["start", "Start frame"], ["start_end", "Start → end"], ["end", "End frame"],
    ["reference", "From references"], ["text", "From text"]];
  const FALLBACK_CAMERA = [["", "Auto"]]; // the real lists come from /api/status

  const state = {
    view: "studio", status: {}, projects: [], project: null, videoId: null, jobs: [], seen: new Set(),
    library: null, filter: "all", folder: "", trayOpen: false, refTarget: null,
  };
  let ws = null; // references into the open project's page
  const shotView = {}; // per shot: which media is on stage
  const shotNote = {}; // per shot: last error to show

  const isActive = (job) => job.state === "queued" || job.state === "running";
  const activeJob = (key, kind) =>
    state.jobs.find((j) => isActive(j) && state.project && j.project === state.project.id && j.shot === key && (!kind || j.kind === kind));

  // ---------- the project tree ----------
  const video = () => {
    const p = state.project;
    return p.videos.find((v) => v.id === state.videoId) || p.videos[0];
  };
  const shotsOf = (v) => v.scenes.flatMap((c) => c.shots);
  const allShots = (p) => p.videos.flatMap(shotsOf);
  function locate(id, p = state.project) {
    for (const v of p.videos) for (const c of v.scenes) for (const s of c.shots) if (s.id === id) return { video: v, scene: c, shot: s };
    return {};
  }
  const shotOf = (id) => locate(id).shot;
  const sceneOf = (id) => video().scenes.find((c) => c.id === id);
  const lengthOf = (v, shot) => shot.seconds || v.seconds;
  const runtimeOf = (v, shots) => shots.reduce((sum, s) => sum + lengthOf(v, s), 0);
  const takeOf = (shot) => (shot.videos.length ? (shot.take != null && shot.take < shot.videos.length ? shot.take : shot.videos.length - 1) : null);
  const emptyShot = (fields = {}) => ({
    id: newId("s"), prompt: "", framing: "", movement: "", seconds: null, seed: null, mode: "start",
    stills: [], chosen: null, end: null, videos: [], take: null, pending: null, ...fields,
  });
  const emptyScene = (fields = {}) => ({ id: newId("c"), heading: "", setting: "", outfit: "", references: [], shots: [], ...fields });
  const hasWork = (shots) => shots.some((s) => s.prompt.trim() || s.stills.length || s.videos.length);

  // ---------- loading ----------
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

  // ---------- saving ----------
  let saveTimer = null;
  let saving = false;
  let dirty = false;

  function setSaveState(text, error = false) {
    if (!ws) return;
    ws.saveState.textContent = text;
    ws.saveState.classList.toggle("error", error);
  }

  function editable(p) {
    return {
      rev: p.rev, title: p.title, settings: { image_model: p.settings.image_model }, story: p.story, references: p.references,
      videos: p.videos.map((v) => ({
        id: v.id, title: v.title, idea: v.idea, ratio: v.ratio, seconds: v.seconds,
        scenes: v.scenes.map((c) => ({
          id: c.id, heading: c.heading, setting: c.setting, outfit: c.outfit, references: c.references,
          shots: c.shots.map((s) => ({ id: s.id, prompt: s.prompt, framing: s.framing, movement: s.movement, seconds: s.seconds,
            seed: s.seed ?? null, mode: s.mode || "start" })),
        })),
      })),
    };
  }

  function markDirty() {
    if (!state.project) return;
    dirty = true;
    setSaveState("Unsaved changes…");
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 700);
  }

  // Take what only the server changes (media, job state, full prompts) from its copy.
  function mergeServer(local, server) {
    const fresh = new Map(allShots(server).map((s) => [s.id, s]));
    for (const shot of allShots(local)) {
      const s = fresh.get(shot.id);
      if (s) Object.assign(shot, { stills: s.stills, chosen: s.chosen, end: s.end, videos: s.videos, take: s.take, pending: s.pending, full_prompt: s.full_prompt, motion_prompt: s.motion_prompt });
    }
  }

  async function save() {
    if (!state.project || !dirty) return;
    if (saving) { saveTimer = setTimeout(save, 300); return; }
    const project = state.project;
    saving = true;
    dirty = false;
    setSaveState("Saving…");
    try {
      const data = await api("PUT", "/api/projects/" + project.id, editable(project));
      project.rev = data.rev;
      mergeServer(project, data);
      if (state.project === project) { setSaveState(dirty ? "Unsaved changes…" : "All changes saved"); updateAll(); }
      const entry = state.projects.find((p) => p.id === project.id);
      if (entry && entry.title !== project.title) { entry.title = project.title; renderProjectList(); }
    } catch (error) {
      if (error.stale) {
        saving = false;
        await reloadProject("This project was changed in another window or by the AI writer, so it was reloaded. Please redo your last change.");
        return;
      }
      dirty = true;
      setSaveState("Could not save: " + error.message, true);
      clearTimeout(saveTimer);
      saveTimer = setTimeout(save, 4000);
    } finally {
      saving = false;
    }
  }

  // Before a job starts, everything typed so far must be on the server, or the job could
  // name a shot the server has not heard of yet. Gives up only if saving fails.
  async function flushSave() {
    clearTimeout(saveTimer);
    for (let tries = 0; tries < 200 && (dirty || saving); tries++) {
      if (saving) { await sleep(40); continue; }
      await save();
      if (dirty && !saving) break; // the save failed; it retries on its own and shows why
    }
  }

  // Replace this window's copy with the server's, keeping the open video and the scroll position.
  async function reloadProject(message, fresh) {
    const id = state.project && state.project.id;
    if (!id) return;
    try {
      fresh = fresh || await api("GET", "/api/projects/" + id);
    } catch (error) { toast(error.message, "error"); return; }
    if (!state.project || state.project.id !== id) return;
    clearTimeout(saveTimer);
    dirty = false;
    const scroll = window.scrollY;
    state.project = fresh;
    if (!fresh.videos.some((v) => v.id === state.videoId)) state.videoId = fresh.videos[0].id;
    renderWorkspace();
    setSaveState("All changes saved");
    window.scrollTo(0, scroll);
    if (message) toast(message);
  }

  // A job finished: take the server's copy whole if its text or order changed elsewhere and
  // nothing here is waiting to be saved, else only its media and job state.
  async function syncProject() {
    const p = state.project;
    const fresh = await api("GET", "/api/projects/" + p.id);
    if (state.project !== p) return;
    if (fresh.rev !== p.rev && !dirty && !saving) await reloadProject("", fresh);
    else { mergeServer(p, fresh); updateAll(); }
  }

  addEventListener("pagehide", () => {
    if (dirty && state.project) {
      fetch("/api/projects/" + state.project.id, {
        method: "PUT", keepalive: true, headers: { "X-Studio": "1", "Content-Type": "application/json" },
        body: JSON.stringify(editable(state.project)),
      });
    }
  });

  // ---------- workspace ----------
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
      castRefs: q(".cast-refs"), chooseRef: q(".choose-ref"), videoTabs: q(".video-tabs"),
      cutTitle: q(".cut-title"), runtime: q(".runtime"), ratio: q(".ratio"), seconds: q(".seconds"),
      timeline: q(".timeline"), writer: q(".writer"), idea: q(".idea-input"), sceneCount: q(".scene-count"),
      count: q(".count-input"), write: q(".write-shots"), scenesBox: q(".scenes"), empty: q(".empty-board"),
      allStills: q(".all-stills"), allVideos: q(".all-videos"), exportMovie: q(".export-movie"), deleteVideo: q(".delete-video"),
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
    ws.idea.value = v.idea;
    ws.writer.open = !shotsOf(v).length;
    ws.deleteVideo.hidden = state.project.videos.length < 2;
    applyRatio();
    renderVideoTabs();
    renderScenes();
  }

  // ---------- references (cast and places) ----------
  const castTarget = () => ({ label: "cast", list: () => state.project.references, after: renderCastRefs });
  const placeTarget = (cid) => ({ label: "place", list: () => sceneOf(cid).references, after: updateAll });
  const countKind = (refs, sound) => refs.filter((r) => isSound(r.file) === sound).length;
  const listFull = (refs) => countKind(refs, false) >= MAX_PHOTOS && countKind(refs, true) >= MAX_SOUNDS;
  // The cast's references, then the scene's, one kind only, each file once: what a shot can send.
  function shotRefs(scene, sound) {
    const seen = new Set();
    return [...state.project.references, ...scene.references]
      .filter((r) => isSound(r.file) === sound && !seen.has(r.file) && seen.add(r.file));
  }

  function renderRefList(list, refs, after) {
    list.replaceChildren(...refs.map((ref, index) => {
      const name = ref.file.split("/").pop();
      const remove = el("button", { class: "btn ghost small", "aria-label": "Remove " + name }, "Remove");
      remove.addEventListener("click", () => { refs.splice(index, 1); after(); markDirty(); });
      if (isSound(ref.file)) {
        return el("li", { class: "ref-item sound" },
          el("span", { class: "ref-sound-icon" }, icon("sound")),
          el("span", { class: "ref-sound" }, el("span", { class: "ref-name" }, "Sound · " + name),
            el("audio", { src: media(ref.file), controls: true, preload: "none", "aria-label": "Play " + name })),
          remove);
      }
      const role = el("select", { "aria-label": "What this photo is for" },
        ...Object.entries(ROLES).map(([value, label]) => el("option", { value }, label)));
      role.value = ref.role;
      role.addEventListener("change", () => { ref.role = role.value; markDirty(); });
      return el("li", { class: "ref-item" }, el("img", { src: media(ref.file), alt: "" }), role, remove);
    }));
  }

  function renderCastRefs() {
    renderRefList(ws.castRefs, state.project.references, renderCastRefs);
    ws.chooseRef.disabled = listFull(state.project.references);
    updateAll();
  }

  // ---------- scenes ----------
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

  // ---------- videos ----------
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

  // ---------- timeline ----------
  function updateTimeline() {
    if (!ws) return;
    const v = video();
    const key = JSON.stringify(v.scenes.map((c) => [c.id, c.heading, c.shots.map((s) => [s.id, lengthOf(v, s),
      s.stills.length ? s.stills[s.chosen ?? s.stills.length - 1].file : "", s.videos.length, !!s.pending, !!activeJob(s.id)])]));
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
        const status = activeJob(shot.id) || shot.pending ? "busy" : shot.videos.length ? "done" : still ? "still" : "empty";
        const words = { busy: "being made", done: "video ready", still: "still only", empty: "nothing yet" }[status];
        const tile = el("button", { class: "tl-shot " + status, title: `Shot ${n}.${i + 1} · ${lengthOf(v, shot)}s · ${words}`, "aria-label": `Shot ${n}.${i + 1}, ${lengthOf(v, shot)} seconds, ${words}` },
          still ? el("img", { src: media(still), alt: "", loading: "lazy" }) : null,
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

  // ---------- updates ----------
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
    ws.exportMovie.disabled = !!activeJob(v.id, "export");
  }

  // ---------- shots ----------
  const jobPath = (id, action) => `/api/projects/${state.project.id}/shots/${id}/${action}`;
  const startIndex = (shot) => (shot.stills.length ? (shot.chosen != null && shot.chosen < shot.stills.length ? shot.chosen : shot.stills.length - 1) : null);
  const endIndex = (shot) => (shot.end != null && shot.end < shot.stills.length ? shot.end : null);

  // Can this mode run for this shot, and what would it send? The server checks again; this is
  // so the menu and the "Sends" line tell the truth before anything is queued.
  function modeInfo(scene, shot, mode) {
    const start = startIndex(shot), end = endIndex(shot);
    if (mode === "start") {
      return start == null ? { ok: false, why: "make a still first" } : { ok: true, sends: `still ${start + 1} as the first frame` };
    }
    if (mode === "end") {
      return end == null ? { ok: false, why: "choose an end still" } : { ok: true, sends: `still ${end + 1} as the last frame` };
    }
    if (mode === "start_end") {
      if (start == null || end == null) return { ok: false, why: "needs a start and an end still" };
      return { ok: true, sends: `still ${start + 1} as the first frame and still ${end + 1} as the last` };
    }
    if (mode === "reference") {
      const own = start != null ? 1 : 0;
      const photos = shotRefs(scene, false), sounds = shotRefs(scene, true);
      const usedPhotos = Math.min(photos.length, MAX_PHOTOS - own), usedSounds = Math.min(sounds.length, MAX_SOUNDS);
      if (!own && !usedPhotos && !usedSounds) return { ok: false, why: "add a still, a photo or a sound" };
      const parts = [own ? "this shot's still" : "", usedPhotos ? plural(usedPhotos, "reference photo") : "",
        usedSounds ? plural(usedSounds, "sound") : ""].filter(Boolean);
      const left = photos.length - usedPhotos + sounds.length - usedSounds;
      return { ok: true, sends: parts.join(", ") + (left ? ` (${left} left out: Agnes takes ${MAX_PHOTOS} pictures and ${MAX_SOUNDS} sounds)` : "") };
    }
    return { ok: true, sends: "the prompt only" };
  }
  // The shot's own mode when it can run, else the first one that can.
  function modeFor(scene, shot) {
    const wanted = shot.mode === "keyframe" ? "start" : shot.mode || "start";
    if (modeInfo(scene, shot, wanted).ok) return wanted;
    return VIDEO_MODES.map(([key]) => key).find((key) => modeInfo(scene, shot, key).ok);
  }

  function makeCard(id) {
    const card = $("#tplShot").content.cloneNode(true).firstElementChild;
    const q = (selector) => $(selector, card);
    const view = (shotView[id] = shotView[id] || {});
    const framings = state.status.framings || FALLBACK_CAMERA;
    const movements = state.status.movements || FALLBACK_CAMERA;
    options(q(".framing"), framings);
    options(q(".movement"), movements);
    q(".prompt").addEventListener("input", (event) => { shotOf(id).prompt = event.target.value; growToFit(event.target); markDirty(); });
    q(".prompt").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); startJob(jobPath(id, "still"), {}, id); }
    });
    q(".framing").addEventListener("change", (event) => { shotOf(id).framing = event.target.value; markDirty(); });
    q(".movement").addEventListener("change", (event) => { shotOf(id).movement = event.target.value; markDirty(); });
    q(".length").addEventListener("change", (event) => {
      shotOf(id).seconds = event.target.value ? Number(event.target.value) : null;
      markDirty();
      updateAll();
    });
    q(".move-up").addEventListener("click", () => moveShot(id, -1));
    q(".move-down").addEventListener("click", () => moveShot(id, 1));
    q(".remove-shot").addEventListener("click", () => removeShot(id));
    q(".make-still").addEventListener("click", () => startJob(jobPath(id, "still"), {}, id));
    q(".video-mode").addEventListener("change", (event) => { shotOf(id).mode = event.target.value; markDirty(); updateAll(); });
    q(".make-video").addEventListener("click", () => startJob(jobPath(id, "video"), { mode: q(".video-mode").value }, id));
    q(".seed").addEventListener("change", (event) => {
      const box = event.target, value = box.value.trim();
      const seed = value === "" ? null : Number(value);
      if (seed !== null && !(Number.isInteger(seed) && seed >= 0 && seed <= 2147483647)) {
        toast("A seed is a whole number from 0 to 2147483647, or empty for a new take each time.", "error");
        box.value = shotOf(id).seed ?? "";
        return;
      }
      shotOf(id).seed = seed;
      markDirty();
    });
    q(".end-still").addEventListener("change", (event) => choose(id, "end", event.target.value === "" ? null : Number(event.target.value)));
    q(".check-again").addEventListener("click", () => startJob(jobPath(id, "video"), { mode: "resume" }, id));
    q(".tab-still").addEventListener("click", () => { view.show = "still"; updateAll(); });
    q(".tab-video").addEventListener("click", () => { view.show = "video"; updateAll(); });
    return card;
  }

  function updateCard(card, scene, shot, sceneIndex, index) {
    const q = (selector) => $(selector, card);
    const v = video();
    const n = `${sceneIndex + 1}.${index + 1}`;
    const view = (shotView[shot.id] = shotView[shot.id] || {});
    const hasStill = shot.stills.length > 0;
    const hasVideo = shot.videos.length > 0;
    const chosen = startIndex(shot);
    const end = endIndex(shot);
    const take = takeOf(shot);

    // Jump to new results as they arrive, and never show media that is not there.
    if (view.nStills !== undefined && shot.stills.length > view.nStills) view.show = "still";
    if (view.nVideos !== undefined && shot.videos.length > view.nVideos) { view.show = "video"; view.video = shot.videos.length - 1; }
    view.nStills = shot.stills.length;
    view.nVideos = shot.videos.length;
    if (!view.show) view.show = hasVideo ? "video" : "still";
    if (view.show === "video" && !hasVideo) view.show = "still";
    if (view.show === "still" && !hasStill && hasVideo) view.show = "video";
    view.video = Math.min(Math.max(view.video ?? take ?? 0, 0), Math.max(shot.videos.length - 1, 0));

    q(".shot-num").textContent = `Shot ${n}`;
    const shots = scene.shots;
    const scenes = v.scenes;
    const up = q(".move-up"), down = q(".move-down"), remove = q(".remove-shot");
    up.disabled = sceneIndex === 0 && index === 0;
    down.disabled = sceneIndex === scenes.length - 1 && index === shots.length - 1;
    up.setAttribute("aria-label", index === 0 ? `Move shot ${n} to the previous scene` : `Move shot ${n} up`);
    down.setAttribute("aria-label", index === shots.length - 1 ? `Move shot ${n} to the next scene` : `Move shot ${n} down`);
    remove.setAttribute("aria-label", `Remove shot ${n}`);
    const prompt = q(".prompt");
    prompt.setAttribute("aria-label", `Prompt for shot ${n}`);
    fill(prompt, shot.prompt);
    growToFit(prompt);
    const framing = q(".framing"), movement = q(".movement"), length = q(".length");
    if (framing.value !== shot.framing) framing.value = shot.framing;
    if (movement.value !== shot.movement) movement.value = shot.movement;
    const lengthKey = String(v.seconds);
    if (length.dataset.key !== lengthKey) {
      length.dataset.key = lengthKey;
      options(length, [["", `Default (${v.seconds}s)`], ...Array.from({ length: 9 }, (_, i) => [String(i + 4), `${i + 4} seconds`])]);
    }
    length.value = shot.seconds ? String(shot.seconds) : "";
    fill(q(".seed"), shot.seed == null ? "" : String(shot.seed));
    q(".seed").setAttribute("aria-label", `Seed for shot ${n}`);
    q(".still-prompt").textContent = shot.full_prompt || "Save a prompt to see the full text.";
    q(".motion-prompt").textContent = shot.motion_prompt || "Save a prompt to see the full text.";

    // Stage
    const showVideo = view.show === "video" && hasVideo;
    const stillFile = hasStill ? shot.stills[chosen].file : null;
    const videoFile = hasVideo ? shot.videos[view.video].file : null;
    const key = showVideo ? "v:" + videoFile : hasStill ? "i:" + stillFile : "none";
    const stage = q(".stage-media");
    if (stage.dataset.key !== key) {
      stage.dataset.key = key;
      if (showVideo) {
        const player = el("video", { src: media(videoFile), controls: true, loop: true, playsinline: true, preload: "metadata", "aria-label": `Take ${view.video + 1} of shot ${n}` });
        if (stillFile) player.poster = media(stillFile);
        stage.replaceChildren(player);
      } else if (hasStill) {
        stage.replaceChildren(el("img", { src: media(stillFile), alt: `Still for shot ${n}` }));
      } else {
        stage.replaceChildren(el("div", { class: "placeholder" }, icon("image"), el("strong", {}, "No still yet"), el("span", { class: "hint" }, "Write a prompt, then make a still.")));
      }
    }
    q(".stage-tabs").hidden = !(hasStill && hasVideo);
    q(".tab-still").setAttribute("aria-pressed", String(!showVideo));
    q(".tab-video").setAttribute("aria-pressed", String(showVideo));
    q(".in-cut").hidden = !(showVideo && view.video === take && shot.videos.length > 1);

    // Versions: stills to animate from, and takes for the cut
    const versionsKey = JSON.stringify([shot.stills.map((s) => s.file), chosen, end, shot.videos.map((x) => x.file), view.video, showVideo, take]);
    const versions = q(".versions");
    versions.hidden = !(hasStill || hasVideo);
    if (versions.dataset.key !== versionsKey) {
      versions.dataset.key = versionsKey;
      const stills = q(".stills-strip"), videos = q(".videos-strip");
      stills.replaceChildren();
      videos.replaceChildren();
      if (hasStill) {
        stills.append(el("span", { class: "strip-label" }, "Stills"));
        shot.stills.forEach((still, i) => {
          const badge = (i === chosen ? "S" : "") + (i === end ? "E" : "");
          const roles = [i === chosen ? "start" : "", i === end ? "end" : ""].filter(Boolean).join(" and ");
          const thumb = el("button", { class: "thumb", "data-badge": badge || null, "aria-pressed": String(i === chosen && !showVideo),
            "aria-label": `Start on still ${i + 1}` + (roles ? ` (now the ${roles} still)` : "") }, el("img", { src: media(still.file), alt: "", loading: "lazy" }));
          thumb.addEventListener("click", () => choose(shot.id, "still", i));
          stills.append(thumb);
        });
        const drop = el("button", { class: "btn ghost small" }, "Remove this still");
        drop.addEventListener("click", () => removeMedia(shot.id, "still", chosen));
        stills.append(drop);
      }
      const endRow = q(".end-row"), endSelect = q(".end-still");
      endRow.hidden = !hasStill;
      options(endSelect, [["", "None"], ...shot.stills.map((_, i) => [String(i), `Still ${i + 1}`])]);
      endSelect.value = end == null ? "" : String(end);
      endSelect.setAttribute("aria-label", `End still for shot ${n}`);
      if (hasVideo) {
        videos.append(el("span", { class: "strip-label" }, "Takes"));
        shot.videos.forEach((clip, i) => {
          const thumb = el("button", { class: "thumb" + (i === take ? " take" : ""), "aria-pressed": String(i === view.video && showVideo), "aria-label": `Show take ${i + 1}` + (i === take ? " (in the cut)" : "") },
            stillFile ? el("img", { src: media(stillFile), alt: "" }) : null, icon("play"));
          thumb.addEventListener("click", () => { view.show = "video"; view.video = i; updateAll(); });
          videos.append(thumb);
        });
        if (showVideo && view.video !== take) {
          const use = el("button", { class: "btn small" }, icon("check"), "Use this take in the cut");
          use.addEventListener("click", () => choose(shot.id, "video", view.video));
          videos.append(use);
        }
        const drop = el("button", { class: "btn ghost small" }, "Remove this take");
        drop.addEventListener("click", () => removeMedia(shot.id, "video", view.video));
        videos.append(drop);
      }
    }

    // Busy state and buttons
    const job = activeJob(shot.id);
    const busy = q(".busy");
    busy.hidden = !job;
    if (job) {
      setWithClock(q(".busy-text"), job.message, job);
      const bar = q(".bar");
      bar.hidden = job.progress == null;
      if (job.progress != null) bar.style.setProperty("--p", job.progress + "%");
    }
    const stillBusy = !!activeJob(shot.id, "still");
    const videoBusy = !!activeJob(shot.id, "video");
    const makeStill = q(".make-still");
    makeStill.textContent = hasStill ? "Make another still" : "Make still";
    makeStill.classList.toggle("primary", !hasStill);
    makeStill.disabled = stillBusy;
    const modeSelect = q(".video-mode");
    const infos = VIDEO_MODES.map(([key, label]) => [key, label, modeInfo(scene, shot, key)]);
    const modeKey = JSON.stringify(infos.map(([key, , info]) => [key, info.ok, info.why]));
    if (modeSelect.dataset.key !== modeKey) {
      modeSelect.dataset.key = modeKey;
      modeSelect.replaceChildren(...infos.map(([key, label, info]) =>
        el("option", { value: key, disabled: !info.ok }, info.ok ? label : `${label} (${info.why})`)));
    }
    const mode = modeFor(scene, shot);
    if (modeSelect.value !== mode) modeSelect.value = mode;
    modeSelect.setAttribute("aria-label", `How to make the video for shot ${n}`);
    q(".video-group").hidden = !!shot.pending;
    const makeVideo = q(".make-video");
    makeVideo.disabled = videoBusy;
    makeVideo.textContent = hasVideo ? "Make another video" : "Make video";
    makeVideo.classList.toggle("primary", hasStill || hasVideo);
    q(".sends").textContent = shot.pending ? "" : "Sends: " + modeInfo(scene, shot, mode).sends + (shot.seed != null ? ` · seed ${shot.seed}` : "");
    q(".check-again").hidden = !shot.pending || videoBusy;
    const download = q(".download");
    const current = showVideo ? videoFile : stillFile;
    download.hidden = !current;
    if (current) { download.href = media(current); download.setAttribute("download", current.split("/").pop()); }

    const status = q(".shot-status");
    const note = shotNote[shot.id];
    status.classList.toggle("error", !job && !shot.pending && !!note);
    status.textContent = job ? "" : shot.pending ? "Agnes was still making a video for this shot. Use Check again." : note || "";
  }

  function addShot(cid) {
    const shot = emptyShot();
    sceneOf(cid).shots.push(shot);
    renderScenes();
    markDirty();
    const card = ws.cards.get(shot.id);
    card.scrollIntoView({ block: "center", behavior: "smooth" });
    $(".prompt", card).focus();
  }

  // Up and down move within a scene; past its first or last shot, into the scene next to it.
  function moveShot(id, delta) {
    const scenes = video().scenes;
    const si = scenes.findIndex((c) => c.shots.some((s) => s.id === id));
    if (si < 0) return;
    const shots = scenes[si].shots;
    const from = shots.findIndex((s) => s.id === id);
    const to = from + delta;
    if (to >= 0 && to < shots.length) {
      [shots[from], shots[to]] = [shots[to], shots[from]];
    } else {
      const target = scenes[si + delta];
      if (!target) return;
      const [shot] = shots.splice(from, 1);
      if (delta < 0) target.shots.push(shot); else target.shots.unshift(shot);
      toast(`Moved to scene ${si + delta + 1}.`);
    }
    renderScenes();
    markDirty();
  }

  async function removeShot(id) {
    const { scene, shot } = locate(id);
    if (shot.prompt.trim() || shot.stills.length || shot.videos.length) {
      const sure = await confirmDialog({
        title: "Remove this shot?",
        body: "Its prompt is removed from the storyboard. Any images and videos stay in the Library.",
        ok: "Remove shot", danger: true,
      });
      if (!sure) return;
    }
    scene.shots = scene.shots.filter((s) => s.id !== id);
    renderScenes();
    markDirty();
  }

  async function choose(id, kind, index) {
    const shot = shotOf(id);
    if (kind === "still") { shot.chosen = index; shotView[id].show = "still"; } else if (kind === "end") shot.end = index; else shot.take = index;
    updateAll();
    try {
      await flushSave();
      mergeServer(state.project, await api("POST", jobPath(id, "choose"), { kind, index }));
      updateAll();
      if (kind === "video") toast("This take goes into the cut.");
      if (kind === "end") toast(index == null ? "No end still: videos are free to end anywhere." : `Still ${index + 1} is now the end still.`);
    } catch (error) { toast(error.message, "error"); }
  }

  async function removeMedia(id, kind, index) {
    try {
      await flushSave();
      mergeServer(state.project, await api("POST", jobPath(id, "remove"), { kind, index }));
      updateAll();
      toast("Removed from this shot. The file is still in the Library.");
    } catch (error) { toast(error.message, "error"); }
  }

  // ---------- jobs ----------
  async function startJob(path, body, shotId) {
    try {
      await flushSave();
      const job = await api("POST", path, body);
      if (shotId) delete shotNote[shotId];
      state.jobs.unshift(job);
      renderTray();
      updateAll();
    } catch (error) {
      if (/^(shot|scene|video) not found/.test(error.message) && state.project) {
        await reloadProject("That shot was changed in another window, so this project was reloaded. Please try again.");
      } else toast(error.message, "error");
    }
  }

  const counts = () => ({
    scenes: Math.min(8, Math.max(1, parseInt(ws.sceneCount.value, 10) || 2)),
    shots: Math.min(8, Math.max(1, parseInt(ws.count.value, 10) || 3)),
  });

  async function onWriteVideo() {
    const p = state.project;
    const v = video();
    if (!v.idea.trim()) { toast("Describe the idea for this video first.", "error"); ws.writer.open = true; ws.idea.focus(); return; }
    if (hasWork(shotsOf(v))) {
      const sure = await confirmDialog({
        title: "Replace this video's scenes?",
        body: "The new scenes and shots replace the ones in this video, including scene settings and place photos. Images and videos you already made stay in the Library.",
        ok: "Replace scenes", danger: true,
      });
      if (!sure) return;
    }
    const { scenes, shots } = counts();
    await startJob(`/api/projects/${p.id}/write`, { video: v.id, idea: v.idea, scenes, shots });
  }

  async function onWriteScene(cid) {
    const v = video();
    const scene = sceneOf(cid);
    if (!v.idea.trim()) { toast("Describe the idea for this video first, in Write with AI.", "error"); ws.writer.open = true; ws.idea.focus(); return; }
    if (hasWork(scene.shots)) {
      const sure = await confirmDialog({
        title: `Rewrite the shots of "${scene.heading || "this scene"}"?`,
        body: "The new shots replace this scene's shots. Images and videos you already made stay in the Library.",
        ok: "Rewrite shots", danger: true,
      });
      if (!sure) return;
    }
    await startJob(`/api/projects/${state.project.id}/write`, { video: v.id, scene: cid, idea: v.idea, scenes: 1, shots: counts().shots });
  }

  async function makeStills(shots) {
    const todo = shots.filter((s) => s.prompt.trim() && !s.stills.length && !activeJob(s.id, "still"));
    if (!todo.length) { toast("Every shot with a prompt already has a still."); return; }
    for (const shot of todo) await startJob(jobPath(shot.id, "still"), {}, shot.id);
    toast(`Making ${plural(todo.length, "still")}. They appear on the cards as they finish.`);
  }

  async function animateAll() {
    const todo = shotsOf(video()).filter((s) => s.prompt.trim() && !s.videos.length && !s.pending && !activeJob(s.id, "video"));
    if (!todo.length) { toast("Every shot already has a take or is being made."); return; }
    const sceneOfShot = (s) => locate(s.id).scene;
    const noStill = todo.filter((s) => modeFor(sceneOfShot(s), s) === "text").length;
    const minutes = todo.length * 8;
    const sure = await confirmDialog({
      title: `Make ${plural(todo.length, "video")}?`,
      body: `Videos are made one at a time on the free tier, about 6 to 10 minutes each: roughly ${minutes} minutes in all, plus any wait while Agnes's queue is full.` +
        " Each shot uses the way its menu shows." +
        (noStill ? ` ${noStill} shot${noStill === 1 ? " is" : "s are"} made from text only.` : ""),
      ok: "Start",
    });
    if (!sure) return;
    for (const shot of todo) await startJob(jobPath(shot.id, "video"), { mode: modeFor(sceneOfShot(shot), shot) }, shot.id);
  }

  // The server already put the written shots into the project; every open window just reloads.
  async function onWritten(job) {
    const result = job.result;
    const words = result.scene ? `${plural(result.shots, "shot")} written` : `${plural(result.scenes, "scene")} with ${plural(result.shots, "shot")} written`;
    if (state.project && state.project.id === job.project) {
      await flushSave(); // anything typed meanwhile is refused as stale and reloaded too
      state.videoId = result.video;
      await reloadProject();
      if (ws) ws.writer.open = false;
      toast(`${words}. Edit anything, then make stills.`);
    } else {
      const entry = state.projects.find((p) => p.id === job.project);
      toast(`${words} for "${entry ? entry.title : job.project}".`);
    }
    loadProjects();
  }

  async function onJobFinished(job) {
    if (job.shot && job.state === "failed") shotNote[job.shot] = job.error;
    if (job.state === "failed") { toast(`${job.label}: ${job.error}`, "error"); return; }
    if (job.state === "cancelled") { toast(`${job.label} was cancelled.`); return; }
    if (job.kind === "write") { await onWritten(job); return; }
    state.library = null;
    if (job.shot) delete shotNote[job.shot];
    if (state.project && job.project === state.project.id) {
      try { await syncProject(); } catch { /* the next poll will try again */ }
    }
    loadProjects();
    if (job.kind === "export" && job.result) toast("Your cut is ready.", "info", { href: media(job.result.file), label: "Download" });
    else toast(`${job.label} is ready.`);
  }

  function handleJobs(jobs, initial) {
    state.jobs = jobs;
    for (const job of jobs) {
      if (isActive(job) || state.seen.has(job.id)) continue;
      state.seen.add(job.id);
      if (!initial) onJobFinished(job);
    }
    renderTray();
    updateAll();
  }

  async function pollLoop() {
    for (;;) {
      await sleep(state.jobs.some(isActive) || state.trayOpen ? 1500 : 5000);
      try { handleJobs((await api("GET", "/api/jobs")).jobs, false); } catch { /* server restarting */ }
    }
  }

  function renderTray() {
    const active = state.jobs.filter(isActive).length;
    const badge = $("#jobsBadge");
    badge.hidden = !active;
    badge.textContent = active;
    const list = $("#jobList");
    list.replaceChildren();
    $("#jobEmpty").hidden = state.jobs.length > 0;
    for (const job of state.jobs.slice(0, 15)) {
      const title = el("span", { class: "job-title" }, isActive(job) ? el("span", { class: "spinner" }) : null, job.label);
      const top = el("div", { class: "job-top" }, title);
      if (isActive(job)) {
        const cancel = el("button", { class: "btn small" }, "Cancel");
        cancel.addEventListener("click", async () => {
          try { await api("POST", `/api/jobs/${job.id}/cancel`, {}); } catch (error) { toast(error.message, "error"); }
        });
        top.append(cancel);
      } else {
        top.append(el("span", { class: "chip " + (job.state === "done" ? "ok" : "") }, job.state));
      }
      const failed = job.state === "failed";
      const message = el("span", { class: "job-msg" + (failed ? " error" : "") });
      setWithClock(message, failed ? job.error : job.message, job);
      const item = el("li", { class: "job" }, top, message);
      if (isActive(job) && job.progress != null) {
        const fillBar = el("span", { class: "bar-fill" });
        fillBar.style.setProperty("--p", job.progress + "%");
        item.append(el("span", { class: "bar" }, fillBar));
      }
      list.append(item);
    }
  }

  // ---------- dialogs: new project, reference, viewer ----------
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

  async function openRefDialog(target) {
    state.refTarget = target;
    $("#refTitle").textContent = target.label === "place" ? "Add a place reference" : "Add a cast reference";
    const dialog = $("#refDialog");
    dialog.showModal();
    const grid = $("#refGrid");
    grid.replaceChildren();
    try {
      const [refs, library] = await Promise.all([api("GET", "/api/references"), api("GET", "/api/library")]);
      const seen = new Set();
      const paths = [...refs.references.map((r) => r.path), ...library.items.filter((i) => i.kind === "image" && /\.(png|jpe?g)$/i.test(i.path)).map((i) => i.path)]
        .filter((path) => !seen.has(path) && seen.add(path));
      $("#refEmpty").hidden = paths.length > 0;
      for (const path of paths.slice(0, 120)) {
        const name = path.split("/").pop();
        const look = isSound(path)
          ? el("span", { class: "tile-media tile-sound" }, icon("sound"), el("span", { class: "tile-name" }, name))
          : el("span", { class: "tile-media", style: null }, el("img", { src: media(path), alt: "", loading: "lazy" }));
        const tile = el("button", { class: "tile", "aria-label": "Use " + name }, look);
        tile.addEventListener("click", () => setReference(path));
        grid.append(tile);
      }
    } catch (error) { toast(error.message, "error"); }
  }

  function setReference(path) {
    const target = state.refTarget || castTarget();
    const refs = target.list();
    const sound = isSound(path);
    if (refs.some((r) => r.file === path)) { toast("That file is already a reference."); return; }
    if (sound && countKind(refs, true) >= MAX_SOUNDS) { toast(`Up to ${MAX_SOUNDS} sounds here.`, "error"); return; }
    if (!sound && countKind(refs, false) >= MAX_PHOTOS) { toast(`Up to ${MAX_PHOTOS} photos here.`, "error"); return; }
    const photos = countKind(refs, false);
    const role = sound ? "sound" : target.label === "place" ? "place" : photos ? "outfit" : "face";
    refs.push({ file: path, role });
    target.after();
    markDirty();
    $("#refDialog").close();
    toast(sound ? "Sound added. Videos made from references use it."
      : target.label === "cast" && photos >= FREE_STILL_PHOTOS
        ? `Photo added. Stills use only the first ${FREE_STILL_PHOTOS} (the free limit); videos from references use it.`
        : "Reference photo added. Choose what it is for in the list.");
  }

  async function uploadReference(file) {
    if (!file) return;
    try {
      const response = await fetch("/api/references", {
        method: "POST", body: file,
        headers: { "X-Studio": "1", "X-Filename": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Upload failed");
      setReference(data.path);
    } catch (error) { toast(error.message, "error"); }
  }

  function openViewer(item) {
    const holder = $("#viewerMedia");
    holder.replaceChildren(item.kind === "video"
      ? el("video", { src: media(item.path), controls: true, autoplay: true, loop: true, playsinline: true })
      : el("img", { src: media(item.path), alt: item.name }));
    $("#viewerTitle").textContent = item.name;
    $("#viewerMeta").textContent = `${item.title} · ${fmtSize(item.size)} · ${timeAgo(item.mtime)}`;
    const download = $("#viewerDownload");
    download.href = media(item.path);
    download.setAttribute("download", item.name);
    const useRef = $("#useRef");
    useRef.hidden = !(state.project && /\.(png|jpe?g)$/i.test(item.path));
    useRef.textContent = "Add to cast references";
    useRef.onclick = () => { $("#viewer").close(); state.refTarget = castTarget(); setReference(item.path); };
    $("#viewer").showModal();
  }

  // ---------- library and settings ----------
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

  // ---------- start ----------
  function bindGlobal() {
    document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => showView(tab.dataset.view)));
    $("#newProject").addEventListener("click", openNewDialog);
    $("#jobsButton").addEventListener("click", () => {
      state.trayOpen = !state.trayOpen;
      $("#jobTray").hidden = !state.trayOpen;
      $("#jobsButton").setAttribute("aria-expanded", String(state.trayOpen));
    });
    $("#closeTray").addEventListener("click", () => $("#jobsButton").click());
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
})();
