import { $, el, icon, api, timeAgo, fmtSize, plural, setWithClock, media, toast, confirmDialog, growToFit, fill } from "./util.js";
import { MAX_PHOTOS, MAX_SOUNDS, VIDEO_MODES, FALLBACK_CAMERA, state, shotView, shotNote, activeJob, video, locate, shotOf, sceneOf, takeOf, emptyShot } from "./state.js";
import { markDirty, mergeServer, flushSave } from "./save.js";
import { castTarget, shotRefs, setReference } from "./refs.js";
import { ws, options, renderScenes, updateAll } from "./board.js";
import { startJob } from "./jobs.js";
import { startFile, frameLabel, badgeFor, renderFrames } from "./frames.js";

const jobPath = (id, action) => `/api/projects/${state.project.id}/shots/${id}/${action}`;

const startIndex = (shot) => (shot.stills.length ? (shot.chosen != null && shot.chosen < shot.stills.length ? shot.chosen : shot.stills.length - 1) : null);

// Can this mode run for this shot, and what would it send? The server checks again; this is
// so the menu and the "Sends" line tell the truth before anything is queued.

function modeInfo(scene, shot, mode) {
  const first = startFile(shot), last = shot.end_frame;
  const label = (file) => frameLabel(state.project, file, shot.id);
  if (mode === "start") {
    return !first ? { ok: false, why: "make a still or pick a start frame" } : { ok: true, sends: `${label(first)} as the first frame` };
  }
  if (mode === "end") {
    return !last ? { ok: false, why: "pick an end frame" } : { ok: true, sends: `${label(last)} as the last frame` };
  }
  if (mode === "start_end") {
    if (!first || !last) return { ok: false, why: "needs a start and an end frame" };
    return { ok: true, sends: `${label(first)} as the first frame and ${label(last)} as the last` };
  }
  if (mode === "reference") {
    const own = startIndex(shot) != null ? 1 : 0;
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
  q(".video-prompt").addEventListener("input", (event) => {
    const shot = shotOf(id);
    shot.video_prompt = event.target.value;
    if (!shot.video_prompt.trim()) shot.video_prompt_mode = null;
    growToFit(event.target);
    markDirty();
    updateAll();
  });
  q(".tab-moment").addEventListener("click", () => showPromptTab(card, id, "moment"));
  q(".tab-motion").addEventListener("click", () => showPromptTab(card, id, "motion"));
  q(".prompt-tabs").addEventListener("keydown", (event) => {  // arrow keys move between the tabs
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    showPromptTab(card, id, view.promptTab === "motion" ? "moment" : "motion", true);
  });
  q(".write-prompt").addEventListener("click", () => writePrompt(id, q(".video-mode").value));
  q(".frames").addEventListener("toggle", () => { const { scene, shot } = locate(id); renderFrames(q(".frames"), id, shot, modeFor(scene, shot)); });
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
  const first = startFile(shot);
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
  updatePromptBox(q, scene, shot, n);
  const shownTake = view.show === "video" ? shot.videos[view.video] : null;
  const recipe = shownTake && shownTake.prompt ? recipeText(shownTake) : "";
  q(".take-recipe-label").hidden = q(".take-recipe").hidden = !recipe;
  q(".take-recipe").textContent = recipe;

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
      stage.replaceChildren(el("div", { class: "placeholder" }, icon("image"), el("strong", {}, "No still yet"), el("span", { class: "hint" }, "Describe the moment, then make a still.")));
    }
  }
  q(".stage-tabs").hidden = !(hasStill && hasVideo);
  q(".tab-still").setAttribute("aria-pressed", String(!showVideo));
  q(".tab-video").setAttribute("aria-pressed", String(showVideo));
  q(".in-cut").hidden = !(showVideo && view.video === take && shot.videos.length > 1);

  // Versions: stills to animate from, and takes for the cut
  const frameMode = modeFor(scene, shot);
  const versionsKey = JSON.stringify([frameMode, shot.start_frame, shot.stills.map((s) => s.file), chosen, first, shot.end_frame, shot.videos.map((x) => x.file), view.video, showVideo, take, shot.approved_still, shot.approved_take]);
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
        const mark = badgeFor(shot, frameMode, still.file), badge = mark.toUpperCase();
        const unused = mark && mark !== badge;
        const roles = [badge.includes("S") ? "start" : "", badge.includes("E") ? "end" : ""].filter(Boolean).join(" and ") + (unused ? ", kept but not sent in this mode" : "");
        const thumb = el("button", { class: "thumb" + (unused ? " unused" : ""), "data-badge": badge || null, "aria-pressed": String(i === chosen && !showVideo),
          "aria-label": `Choose still ${i + 1}` + (roles ? ` (now the ${roles} frame)` : "") }, el("img", { src: media(still.file), alt: "", loading: "lazy" }));
        thumb.addEventListener("click", () => choose(shot.id, "still", i));
        stills.append(thumb);
      });
      const stillOk = shot.approved_still === shot.stills[chosen].file;
      const okStill = el("button", { class: "btn small" + (stillOk ? " approved" : ""), "aria-pressed": String(stillOk),
        title: stillOk ? "Approved: Animate all will animate it. Click to take the approval back." : "Approve this still, so Animate all animates it" },
        icon("check"), stillOk ? "Still approved" : "Approve still");
      okStill.addEventListener("click", () => approve(shot.id, "still", !stillOk));
      stills.append(okStill);
      const drop = el("button", { class: "btn ghost small" }, "Remove this still");
      drop.addEventListener("click", () => removeMedia(shot.id, "still", chosen));
      stills.append(drop);
    }
    renderFrames(q(".frames"), shot.id, shot, frameMode);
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
      const takeOk = take != null && shot.approved_take === shot.videos[take].file;
      if (showVideo && view.video === take) {
        const okTake = el("button", { class: "btn small" + (takeOk ? " approved" : ""), "aria-pressed": String(takeOk) },
          icon("check"), takeOk ? "Take approved" : "Approve take");
        okTake.addEventListener("click", () => approve(shot.id, "take", !takeOk));
        videos.append(okTake);
      }
      const shown = shot.videos[view.video];
      if (showVideo && shown && shown.prompt) {
        const again = el("button", { class: "btn small", title: "Same prompt, pictures, sounds and seed" }, "Remake exactly");
        again.addEventListener("click", () => startJob(jobPath(shot.id, "remake"), { index: view.video }, shot.id));
        const reseed = el("button", { class: "btn small", title: "Same prompt, pictures and sounds, a new seed" }, "Remake, new seed");
        reseed.addEventListener("click", () => startJob(jobPath(shot.id, "remake"), { index: view.video, new_seed: true }, shot.id));
        videos.append(again, reseed);
      }
      if (showVideo && view.video === take) {
        const chain = el("button", { class: "btn small", title: "Its last frame becomes the next shot's start frame, so the cut flows on" }, "Start next shot here");
        chain.addEventListener("click", () => startJob(jobPath(shot.id, "chain"), {}, shot.id));
        videos.append(chain);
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

// A take's recipe in plain words: what was sent, so you can see why it looks the way it does.

function recipeText(take) {
  const files = take.files || {};
  const name = (f) => f.split("/").pop();
  const parts = [`${modeLabel(take.mode)} · ${take.seconds}s · ${take.ratio} · seed ${take.seed ?? "random"} · ${take.model}`];
  if (files.first_frame) parts.push(`Start frame: ${name(files.first_frame)}`);
  if (files.last_frame) parts.push(`End frame: ${name(files.last_frame)}`);
  (files.images || []).forEach((f, i) => parts.push(`<Picture ${i + 1}>: ${name(f)}`));
  (files.audios || []).forEach((f, i) => parts.push(`<Audio ${i + 1}>: ${name(f)}`));
  return parts.join("\n") + "\n\n" + take.prompt;
}

const modeLabel = (key) => (VIDEO_MODES.find(([k]) => k === key) || [key, key])[1];

// Which video prompt Make video will send in the chosen mode: the written one when it was
// written for that mode, else the one built from the layers.

function promptSource(scene, shot) {
  const mode = modeFor(scene, shot);
  if (!(shot.video_prompt || "").trim()) return { source: "built", mode };
  return { source: shot.video_prompt_mode == null || shot.video_prompt_mode === mode ? "written" : "stale", mode };
}

// Moment and Motion share one box: one tab shows at a time, remembered per shot.
function showPromptTab(card, id, tab, focus = false) {
  const view = (shotView[id] = shotView[id] || {});
  view.promptTab = tab;
  const motion = tab === "motion";
  for (const [button, on] of [[$(".tab-moment", card), !motion], [$(".tab-motion", card), motion]]) {
    button.setAttribute("aria-selected", String(on));
    button.tabIndex = on ? 0 : -1;
  }
  $(".moment-panel", card).hidden = motion;
  $(".motion-panel", card).hidden = !motion;
  const area = $(motion ? ".video-prompt" : ".prompt", card);
  growToFit(area);
  if (focus) $(motion ? ".tab-motion" : ".tab-moment", card).focus();
}

function updatePromptBox(q, scene, shot, n) {
  const area = q(".video-prompt");
  const { source, mode } = promptSource(scene, shot);
  const view = shotView[shot.id] || {};
  if ((view.promptTab === "motion") === q(".motion-panel").hidden) showPromptTab(q(".motion-panel").closest(".shot"), shot.id, view.promptTab || "moment");
  q(".motion-dot").dataset.source = source;
  q(".motion-status").dataset.source = source;
  const status = source === "written" && shot.video_prompt_mode == null ? "Your own motion prompt, used in every mode."
    : source === "written" ? `Written for ${modeLabel(mode)}, and used.`
    : source === "stale" ? `Written for ${modeLabel(shot.video_prompt_mode)}, so not used in ${modeLabel(mode)}. Write it again.`
    : "Empty: the video uses the prompt built from the moment and the layers.";
  q(".motion-status").textContent = status;
  q(".tab-motion").title = "How it moves: the video prompt. " + status;
  q(".tab-moment").setAttribute("aria-label", `Moment of shot ${n}`);
  q(".tab-motion").setAttribute("aria-label", `Motion of shot ${n}: ${status}`);
  fill(area, shot.video_prompt || "");
  if (!q(".motion-panel").hidden) growToFit(area);
  area.setAttribute("aria-label", `Video prompt for shot ${n}`);
  const button = q(".write-prompt");
  button.disabled = !!activeJob(shot.id, "prompt") || !shot.prompt.trim();
  button.textContent = (shot.video_prompt || "").trim() ? "Write it again" : "Write prompt";
  button.title = shot.prompt.trim() ? `Write a prompt for ${modeLabel(mode)}` : "Describe this moment first";
}

async function writePrompt(id, mode) {
  const shot = shotOf(id);
  if ((shot.video_prompt || "").trim()) {
    const sure = await confirmDialog({ title: "Replace this video prompt?", body: "Writing it again replaces the prompt in the box, with any edits you made.", ok: "Write it again", danger: true });
    if (!sure) return;
  }
  const card = ws.cards.get(id);
  if (card) showPromptTab(card, id, "motion");
  startJob(jobPath(id, "prompt"), { mode }, id);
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

async function choose(id, kind, index, file) {
  const shot = shotOf(id);
  if (kind === "still") { shot.chosen = index; shotView[id].show = "still"; } else if (kind === "video") shot.take = index; else shot[kind] = file;
  updateAll();
  try {
    await flushSave();
    mergeServer(state.project, await api("POST", jobPath(id, "choose"), { kind, index, file }));
    updateAll();
    if (kind === "video") toast("This take goes into the cut.");
    if (kind === "end_frame") toast(file == null ? "No end frame: videos are free to end anywhere." : "End frame set.");
    if (kind === "start_frame") toast(file == null ? "Start frame cleared: videos start on this shot's own still." : "Start frame set.");
  } catch (error) { toast(error.message, "error"); }
}

async function approve(id, what, value) {
  try {
    await flushSave();
    mergeServer(state.project, await api("POST", jobPath(id, "approve"), { what, value }));
    updateAll();
    if (value) toast(what === "still" ? "Still approved. Animate all will animate this shot." : "Take approved.");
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

export { jobPath, startIndex, modeInfo, modeFor, makeCard, updateCard, addShot, moveShot, removeShot, choose, removeMedia, openViewer };
