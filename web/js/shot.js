import { $, el, icon, api, timeAgo, fmtSize, plural, setWithClock, media, toast, confirmDialog, growToFit, fill } from "./util.js";
import { MAX_PHOTOS, MAX_SOUNDS, VIDEO_MODES, FALLBACK_CAMERA, state, shotView, shotNote, activeJob, video, locate, shotOf, sceneOf, takeOf, emptyShot } from "./state.js";
import { markDirty, mergeServer, flushSave } from "./save.js";
import { castTarget, shotRefs, setReference } from "./refs.js";
import { ws, options, renderScenes, updateAll } from "./board.js";
import { startJob } from "./jobs.js";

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

export { jobPath, startIndex, endIndex, modeInfo, modeFor, makeCard, updateCard, addShot, moveShot, removeShot, choose, removeMedia, openViewer };
