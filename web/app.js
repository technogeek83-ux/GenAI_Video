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
    if (!response.ok) throw new Error((data && data.error) || `Request failed (${response.status})`);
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
  // A running job's clock is counted here, every second, from the time the server says it started.
  const sinceText = (started) => ` · ${fmtClock(Math.max(0, Math.floor(Date.now() / 1000) - started))}`;
  function setWithClock(node, text, job) {
    node.textContent = text.replace(/ \(\d+m\d\ds\)$/, "");  // older servers put a clock in the text
    if (job.started && isActive(job)) node.append(el("span", { "data-since": String(job.started) }, sinceText(job.started)));
  }
  setInterval(() => {
    for (const node of document.querySelectorAll("[data-since]")) node.textContent = sinceText(Number(node.dataset.since));
  }, 1000);
  const newId = () => "s" + Math.random().toString(36).slice(2, 8).padEnd(3, "0");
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

  // ---------- state ----------
  const RATIO_NAMES = {
    "16:9": "Widescreen 16:9", "9:16": "Vertical 9:16", "4:3": "Classic 4:3",
    "3:4": "Portrait 3:4", "1:1": "Square 1:1", "21:9": "Cinema 21:9",
  };
  const MODELS = ["agnes-image-2.5-flash", "agnes-image-2.1-flash", "agnes-image-2.0-flash"];

  const state = {
    view: "studio", status: {}, projects: [], project: null, jobs: [], seen: new Set(),
    library: null, filter: "all", folder: "", trayOpen: false,
  };
  let ws = null; // references into the open project's page
  const shotView = {}; // per shot: which media is on stage
  const shotNote = {}; // per shot: last error to show

  const isActive = (job) => job.state === "queued" || job.state === "running";
  const activeJob = (shotId, kind) =>
    state.jobs.find((j) => isActive(j) && state.project && j.project === state.project.id && j.shot === shotId && (!kind || j.kind === kind));
  const projectJob = (kind) =>
    state.jobs.find((j) => isActive(j) && state.project && j.project === state.project.id && j.kind === kind);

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
      const button = el("button", { class: "project-item", "aria-current": String(!!state.project && state.project.id === p.id) },
        thumb,
        el("span", { class: "project-text" },
          el("span", { class: "project-name" }, p.title), el("br"),
          el("span", { class: "project-sub" }, `${p.shots} shot${p.shots === 1 ? "" : "s"} · ${timeAgo(p.updated)}`)));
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
      title: p.title, settings: p.settings, story: p.story, references: p.references,
      shots: p.shots.map((s) => ({ id: s.id, prompt: s.prompt })),
    };
  }

  function markDirty() {
    if (!state.project) return;
    dirty = true;
    setSaveState("Unsaved changes…");
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 700);
  }

  function mergeServer(local, server) {
    for (const shot of local.shots) {
      const fresh = server.shots.find((s) => s.id === shot.id);
      if (fresh) Object.assign(shot, { stills: fresh.stills, chosen: fresh.chosen, videos: fresh.videos, pending: fresh.pending, full_prompt: fresh.full_prompt });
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
      mergeServer(project, data);
      if (state.project === project) { setSaveState("All changes saved"); updateAllCards(); }
      const entry = state.projects.find((p) => p.id === project.id);
      if (entry && entry.title !== project.title) { entry.title = project.title; renderProjectList(); }
    } catch (error) {
      dirty = true;
      setSaveState("Could not save: " + error.message, true);
      saveTimer = setTimeout(save, 4000);
    } finally {
      saving = false;
    }
  }

  async function flushSave() {
    clearTimeout(saveTimer);
    if (dirty) await save();
    while (saving) await sleep(40);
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
    ws = { root: $(".project", node), cards: new Map() };
    const q = (selector) => $(selector, node);
    Object.assign(ws, {
      title: q(".title-input"), saveState: q(".save-state"), ratio: q(".ratio"), seconds: q(".seconds"), model: q(".model"),
      story: q(".story"), idea: q(".idea-input"), character: q(".character-input"), outfit: q(".outfit-input"), style: q(".style-input"),
      refList: q(".ref-list"), chooseRef: q(".choose-ref"), count: q(".count-input"), write: q(".write-shots"),
      shots: q(".shots"), empty: q(".empty-board"), shotCount: q(".shot-count"), allStills: q(".all-stills"),
      allVideos: q(".all-videos"), exportMovie: q(".export-movie"),
    });

    ws.title.value = p.title;
    for (const [value, label] of Object.entries(RATIO_NAMES)) ws.ratio.append(el("option", { value }, label));
    for (let s = 4; s <= 12; s++) ws.seconds.append(el("option", { value: s }, `${s} seconds`));
    for (const m of MODELS) ws.model.append(el("option", { value: m }, m.replace("agnes-", "")));
    ws.ratio.value = p.settings.ratio;
    ws.seconds.value = p.settings.seconds;
    ws.model.value = p.settings.image_model;
    ws.idea.value = p.story.idea;
    ws.character.value = p.story.character;
    ws.outfit.value = p.story.outfit;
    ws.style.value = p.story.style;
    ws.story.open = !p.shots.length;
    setSaveState(p.shots.length ? "All changes saved" : "");

    ws.title.addEventListener("input", () => { p.title = ws.title.value; markDirty(); });
    ws.ratio.addEventListener("change", () => {
      p.settings.ratio = ws.ratio.value;
      applyRatio();
      markDirty();
      if (p.shots.some((s) => s.stills.length || s.videos.length)) toast("New stills and videos will use this shape. Existing ones keep theirs.");
    });
    ws.seconds.addEventListener("change", () => { p.settings.seconds = Number(ws.seconds.value); markDirty(); });
    ws.model.addEventListener("change", () => { p.settings.image_model = ws.model.value; markDirty(); });
    for (const [field, input] of [["idea", ws.idea], ["character", ws.character], ["outfit", ws.outfit], ["style", ws.style]]) {
      input.addEventListener("input", () => { p.story[field] = input.value; markDirty(); });
    }
    q(".choose-ref").addEventListener("click", openRefDialog);
    ws.write.addEventListener("click", onWrite);
    q(".add-shot").addEventListener("click", addShot);
    ws.allStills.addEventListener("click", makeAllStills);
    ws.allVideos.addEventListener("click", animateAll);
    ws.exportMovie.addEventListener("click", () => startJob(`/api/projects/${p.id}/export`, {}));
    q(".open-folder").addEventListener("click", async () => {
      try { await api("POST", `/api/projects/${p.id}/open-folder`, {}); } catch (error) { toast(error.message, "error"); }
    });
    q(".delete-project").addEventListener("click", deleteProject);

    root.append(node);
    applyRatio();
    updateReference();
    renderShots();
  }

  function applyRatio() {
    const [w, h] = state.project.settings.ratio.split(":").map(Number);
    ws.root.style.setProperty("--ratio", `${w} / ${h}`);
    ws.root.style.setProperty("--stage-max", (w >= h ? 480 : Math.round((480 * w) / h)) + "px");
  }

  const ROLES = { face: "Face", outfit: "Outfit", place: "Place", style: "Style", other: "Other" };
  const MAX_REFERENCES = 5;

  function updateReference() {
    const p = state.project;
    ws.refList.replaceChildren(...p.references.map((ref, index) => {
      const role = el("select", { "aria-label": "What this photo is for" },
        ...Object.entries(ROLES).map(([value, label]) => el("option", { value }, label)));
      role.value = ref.role;
      role.addEventListener("change", () => { ref.role = role.value; markDirty(); });
      const remove = el("button", { class: "btn ghost small", "aria-label": "Remove this reference photo" }, "Remove");
      remove.addEventListener("click", () => { p.references.splice(index, 1); updateReference(); markDirty(); });
      return el("li", { class: "ref-item" }, el("img", { src: media(ref.file), alt: "" }), role, remove);
    }));
    ws.chooseRef.disabled = p.references.length >= MAX_REFERENCES;
    updateAllCards();
  }

  function updateBoardButtons() {
    if (!ws) return;
    const p = state.project;
    const writing = projectJob("write");
    ws.write.disabled = !!writing;
    ws.write.replaceChildren(writing ? el("span", { class: "spinner" }) : icon("sparkle"), writing ? "Writing shots…" : "Write shots with AI");
    ws.allStills.disabled = !p.shots.length;
    ws.allVideos.disabled = !p.shots.length;
    ws.exportMovie.hidden = !(state.status.ffmpeg && p.shots.some((s) => s.videos.length));
    ws.exportMovie.disabled = !!projectJob("export");
  }

  // ---------- shots ----------
  function renderShots() {
    const p = state.project;
    const wanted = new Set(p.shots.map((s) => s.id));
    for (const [id, card] of ws.cards) if (!wanted.has(id)) { card.remove(); ws.cards.delete(id); }
    p.shots.forEach((shot, index) => {
      let card = ws.cards.get(shot.id);
      if (!card) { card = makeCard(shot.id); ws.cards.set(shot.id, card); }
      if (ws.shots.children[index] !== card) ws.shots.insertBefore(card, ws.shots.children[index] || null);
    });
    ws.shotCount.textContent = p.shots.length ? `(${p.shots.length})` : "";
    ws.empty.hidden = p.shots.length > 0;
    ws.shots.hidden = !p.shots.length;
    updateAllCards();
  }

  function updateAllCards() {
    if (!ws) return;
    state.project.shots.forEach((shot, index) => {
      const card = ws.cards.get(shot.id);
      if (card) updateCard(card, shot, index);
    });
    updateBoardButtons();
  }

  const shotOf = (id) => state.project.shots.find((s) => s.id === id);
  const jobPath = (id, action) => `/api/projects/${state.project.id}/shots/${id}/${action}`;

  function makeCard(id) {
    const card = $("#tplShot").content.cloneNode(true).firstElementChild;
    const q = (selector) => $(selector, card);
    const view = (shotView[id] = shotView[id] || {});
    q(".prompt").addEventListener("input", (event) => { shotOf(id).prompt = event.target.value; growToFit(event.target); markDirty(); });
    q(".prompt").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); startJob(jobPath(id, "still"), {}, id); }
    });
    q(".move-up").addEventListener("click", () => moveShot(id, -1));
    q(".move-down").addEventListener("click", () => moveShot(id, 1));
    q(".remove-shot").addEventListener("click", () => removeShot(id));
    q(".make-still").addEventListener("click", () => startJob(jobPath(id, "still"), {}, id));
    q(".animate").addEventListener("click", () => startJob(jobPath(id, "video"), { mode: "keyframe" }, id));
    q(".ref-video").addEventListener("click", () => startJob(jobPath(id, "video"), { mode: "reference" }, id));
    q(".text-video").addEventListener("click", () => startJob(jobPath(id, "video"), { mode: "text" }, id));
    q(".check-again").addEventListener("click", () => startJob(jobPath(id, "video"), { mode: "resume" }, id));
    q(".tab-still").addEventListener("click", () => { view.show = "still"; updateAllCards(); });
    q(".tab-video").addEventListener("click", () => { view.show = "video"; updateAllCards(); });
    return card;
  }

  function updateCard(card, shot, index) {
    const q = (selector) => $(selector, card);
    const n = index + 1;
    const view = (shotView[shot.id] = shotView[shot.id] || {});
    const hasStill = shot.stills.length > 0;
    const hasVideo = shot.videos.length > 0;
    const chosen = hasStill ? (shot.chosen ?? shot.stills.length - 1) : null;

    // Jump to new results as they arrive, and never show media that is not there.
    if (view.nStills !== undefined && shot.stills.length > view.nStills) view.show = "still";
    if (view.nVideos !== undefined && shot.videos.length > view.nVideos) { view.show = "video"; view.video = shot.videos.length - 1; }
    view.nStills = shot.stills.length;
    view.nVideos = shot.videos.length;
    if (!view.show) view.show = hasVideo ? "video" : "still";
    if (view.show === "video" && !hasVideo) view.show = "still";
    if (view.show === "still" && !hasStill && hasVideo) view.show = "video";
    view.video = Math.min(Math.max(view.video ?? shot.videos.length - 1, 0), Math.max(shot.videos.length - 1, 0));

    q(".shot-num").textContent = `Shot ${n}`;
    const up = q(".move-up"), down = q(".move-down"), remove = q(".remove-shot");
    up.disabled = index === 0;
    down.disabled = index === state.project.shots.length - 1;
    up.setAttribute("aria-label", `Move shot ${n} up`);
    down.setAttribute("aria-label", `Move shot ${n} down`);
    remove.setAttribute("aria-label", `Remove shot ${n}`);
    const prompt = q(".prompt");
    prompt.setAttribute("aria-label", `Prompt for shot ${n}`);
    if (document.activeElement !== prompt && prompt.value !== shot.prompt) prompt.value = shot.prompt;
    growToFit(prompt);
    q(".full .mono").textContent = shot.full_prompt || "Save a prompt to see the full text.";

    // Stage
    const showVideo = view.show === "video" && hasVideo;
    const stillFile = hasStill ? shot.stills[chosen].file : null;
    const videoFile = hasVideo ? shot.videos[view.video].file : null;
    const key = showVideo ? "v:" + videoFile : hasStill ? "i:" + stillFile : "none";
    const stage = q(".stage-media");
    if (stage.dataset.key !== key) {
      stage.dataset.key = key;
      if (showVideo) {
        const video = el("video", { src: media(videoFile), controls: true, loop: true, playsinline: true, preload: "metadata", "aria-label": `Video for shot ${n}` });
        if (stillFile) video.poster = media(stillFile);
        stage.replaceChildren(video);
      } else if (hasStill) {
        stage.replaceChildren(el("img", { src: media(stillFile), alt: `Still for shot ${n}` }));
      } else {
        stage.replaceChildren(el("div", { class: "placeholder" }, icon("image"), el("strong", {}, "No still yet"), el("span", { class: "hint" }, "Write a prompt, then make a still.")));
      }
    }
    q(".stage-tabs").hidden = !(hasStill && hasVideo);
    q(".tab-still").setAttribute("aria-pressed", String(!showVideo));
    q(".tab-video").setAttribute("aria-pressed", String(showVideo));

    // Versions
    const versionsKey = JSON.stringify([shot.stills.map((s) => s.file), chosen, shot.videos.map((v) => v.file), view.video, showVideo]);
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
          const thumb = el("button", { class: "thumb", "aria-pressed": String(i === chosen && !showVideo), "aria-label": `Use still ${i + 1}` }, el("img", { src: media(still.file), alt: "", loading: "lazy" }));
          thumb.addEventListener("click", () => chooseStill(shot.id, i));
          stills.append(thumb);
        });
        const drop = el("button", { class: "btn ghost small" }, "Remove this still");
        drop.addEventListener("click", () => removeMedia(shot.id, "still", chosen));
        stills.append(drop);
      }
      if (hasVideo) {
        videos.append(el("span", { class: "strip-label" }, "Videos"));
        shot.videos.forEach((video, i) => {
          const thumb = el("button", { class: "thumb", "aria-pressed": String(i === view.video && showVideo), "aria-label": `Show video ${i + 1}` },
            stillFile ? el("img", { src: media(stillFile), alt: "" }) : null, icon("play"));
          thumb.addEventListener("click", () => { view.show = "video"; view.video = i; updateAllCards(); });
          videos.append(thumb);
        });
        const drop = el("button", { class: "btn ghost small" }, "Remove this video");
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
    const animate = q(".animate");
    animate.hidden = !hasStill || !!shot.pending;
    animate.disabled = videoBusy;
    const refVideo = q(".ref-video");
    const generated = new Set(state.project.shots.flatMap((s) => s.stills.map((st) => st.file)));
    refVideo.hidden = !!shot.pending || !(hasStill || state.project.references.some((r) => generated.has(r.file)));
    refVideo.disabled = videoBusy;
    q(".text-video").hidden = !!shot.pending;
    q(".text-video").disabled = videoBusy;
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

  // Make a prompt box as tall as its text (up to a limit), so nothing is hidden behind a scrollbar.
  function growToFit(box) {
    if (!box.offsetParent) return; // not visible yet; measured on the next update
    box.style.setProperty("height", "auto");
    box.style.setProperty("height", Math.min(box.scrollHeight + 2, 260) + "px");
  }

  function addShot() {
    const shot = { id: newId(), prompt: "", stills: [], chosen: null, videos: [], pending: null };
    state.project.shots.push(shot);
    renderShots();
    markDirty();
    const card = ws.cards.get(shot.id);
    card.scrollIntoView({ block: "center", behavior: "smooth" });
    $(".prompt", card).focus();
  }

  function moveShot(id, delta) {
    const shots = state.project.shots;
    const from = shots.findIndex((s) => s.id === id);
    const to = from + delta;
    if (to < 0 || to >= shots.length) return;
    [shots[from], shots[to]] = [shots[to], shots[from]];
    renderShots();
    markDirty();
  }

  async function removeShot(id) {
    const shot = shotOf(id);
    if (shot.prompt.trim() || shot.stills.length || shot.videos.length) {
      const sure = await confirmDialog({
        title: "Remove this shot?",
        body: "Its prompt is removed from the storyboard. Any images and videos stay in the Library.",
        ok: "Remove shot", danger: true,
      });
      if (!sure) return;
    }
    state.project.shots = state.project.shots.filter((s) => s.id !== id);
    renderShots();
    markDirty();
  }

  async function chooseStill(id, index) {
    const shot = shotOf(id);
    shot.chosen = index;
    shotView[id].show = "still";
    updateAllCards();
    try {
      await flushSave();
      mergeServer(state.project, await api("POST", jobPath(id, "choose"), { index }));
    } catch (error) { toast(error.message, "error"); }
  }

  async function removeMedia(id, kind, index) {
    try {
      await flushSave();
      mergeServer(state.project, await api("POST", jobPath(id, "remove"), { kind, index }));
      updateAllCards();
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
      updateAllCards();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function onWrite() {
    const p = state.project;
    if (!p.story.idea.trim()) { toast("Describe your idea first.", "error"); ws.idea.focus(); return; }
    if (p.shots.some((s) => s.prompt.trim() || s.stills.length || s.videos.length)) {
      const sure = await confirmDialog({
        title: "Replace the current shots?",
        body: "The new shots replace the ones on the storyboard. Images and videos you already made stay in the Library.",
        ok: "Replace shots", danger: true,
      });
      if (!sure) return;
    }
    const count = Math.min(12, Math.max(1, parseInt(ws.count.value, 10) || 4));
    await startJob(`/api/projects/${p.id}/write`, { idea: p.story.idea, character: p.story.character, outfit: p.story.outfit, count });
  }

  async function makeAllStills() {
    const todo = state.project.shots.filter((s) => s.prompt.trim() && !s.stills.length && !activeJob(s.id, "still"));
    if (!todo.length) { toast("Every shot with a prompt already has a still."); return; }
    for (const shot of todo) await startJob(jobPath(shot.id, "still"), {}, shot.id);
    toast(`Making ${todo.length} still${todo.length === 1 ? "" : "s"}. They appear on the cards as they finish.`);
  }

  async function animateAll() {
    const todo = state.project.shots.filter((s) => s.prompt.trim() && !s.videos.length && !s.pending && !activeJob(s.id, "video"));
    if (!todo.length) { toast("Every shot already has a video or is being made."); return; }
    const noStill = todo.filter((s) => !s.stills.length).length;
    const minutes = todo.length * 8;
    const sure = await confirmDialog({
      title: `Make ${todo.length} video${todo.length === 1 ? "" : "s"}?`,
      body: `Videos are made one at a time on the free tier, about 6 to 10 minutes each: roughly ${minutes} minutes in all, plus any wait while Agnes's queue is full.` +
        (noStill ? ` ${noStill} shot${noStill === 1 ? " has" : "s have"} no still, so ${noStill === 1 ? "it" : "they"} will be made from text only.` : ""),
      ok: "Start",
    });
    if (!sure) return;
    for (const shot of todo) {
      const mode = shot.stills.length ? "keyframe" : "text";
      await startJob(jobPath(shot.id, "video"), { mode }, shot.id);
    }
  }

  async function applyWritten(job) {
    const { outfit, shots } = job.result;
    const fresh = shots.map((prompt) => ({ id: newId(), prompt, stills: [], chosen: null, videos: [], pending: null }));
    if (state.project && state.project.id === job.project) {
      const p = state.project;
      p.shots = fresh;
      if (!p.story.outfit.trim() && outfit) { p.story.outfit = outfit; ws.outfit.value = outfit; }
      ws.story.open = false;
      renderShots();
      markDirty();
      await save();
      toast(`${fresh.length} shots written. Edit any prompt, then make stills.`);
      return;
    }
    try {
      const other = await api("GET", "/api/projects/" + job.project);
      await api("PUT", "/api/projects/" + job.project, {
        story: { outfit: other.story.outfit || outfit }, shots: fresh.map((s) => ({ id: s.id, prompt: s.prompt })),
      });
      toast(`Shots written for "${other.title}".`);
      loadProjects();
    } catch (error) { toast(error.message, "error"); }
  }

  async function onJobFinished(job) {
    if (job.shot && job.state === "failed") shotNote[job.shot] = job.error;
    if (job.state === "failed") { toast(`${job.label}: ${job.error}`, "error"); return; }
    if (job.state === "cancelled") { toast(`${job.label} was cancelled.`); return; }
    if (job.kind === "write") { await applyWritten(job); return; }
    state.library = null;
    if (job.shot) delete shotNote[job.shot];
    if (state.project && job.project === state.project.id) {
      try {
        mergeServer(state.project, await api("GET", "/api/projects/" + job.project));
        updateAllCards();
      } catch { /* the next poll will try again */ }
    }
    loadProjects();
    if (job.kind === "export" && job.result) toast("Your movie is ready.", "info", { href: media(job.result.file), label: "Download" });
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
    updateAllCards();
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
        const fill = el("span", { class: "bar-fill" });
        fill.style.setProperty("--p", job.progress + "%");
        item.append(el("span", { class: "bar" }, fill));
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
      if (ws) ws.idea.focus();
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

  async function openRefDialog() {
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
        const tile = el("button", { class: "tile", "aria-label": "Use " + path.split("/").pop() },
          el("span", { class: "tile-media", style: null }, el("img", { src: media(path), alt: "", loading: "lazy" })));
        tile.addEventListener("click", () => setReference(path));
        grid.append(tile);
      }
    } catch (error) { toast(error.message, "error"); }
  }

  function setReference(path) {
    const refs = state.project.references;
    if (refs.some((r) => r.file === path)) { toast("That photo is already a reference."); return; }
    if (refs.length >= MAX_REFERENCES) { toast(`Up to ${MAX_REFERENCES} reference photos.`, "error"); return; }
    refs.push({ file: path, role: refs.length ? "outfit" : "face" });
    updateReference();
    markDirty();
    $("#refDialog").close();
    toast("Reference photo added. Choose what it is for in the list.");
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
    useRef.onclick = () => { $("#viewer").close(); setReference(item.path); };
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
    if (!state.status.has_key) key.append(" Add ", el("code", {}, "AGNES_API_KEY=sk-..."), " to the .env file one folder above this project.");
    $("#folderLine").textContent = "Your work is saved in: " + (state.status.output || "the output folder");
    $("#ffmpegLine").textContent = state.status.ffmpeg
      ? "ffmpeg found: “Export movie” can join your clips."
      : "ffmpeg not found: install it to enable “Export movie”.";
  }

  function showView(name) {
    state.view = name;
    for (const [view, id] of [["studio", "#viewStudio"], ["library", "#viewLibrary"], ["settings", "#viewSettings"]]) $(id).hidden = view !== name;
    document.querySelectorAll(".tab").forEach((tab) => {
      if (tab.dataset.view === name) tab.setAttribute("aria-current", "page"); else tab.removeAttribute("aria-current");
    });
    if (name === "library") loadLibrary();
    if (name === "settings") { loadStatus().then(renderSettings); }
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
