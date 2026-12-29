import { sleep, api, media, toast } from "./util.js";
import { state, video, allShots } from "./state.js";
import { ws, renderProjectList, renderWorkspace, updateAll } from "./board.js";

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
      music: v.music ?? null, tempo: v.tempo ?? null, beats_per_bar: v.beats_per_bar || 4,
      scenes: v.scenes.map((c) => ({
        id: c.id, heading: c.heading, setting: c.setting, outfit: c.outfit, references: c.references,
        shots: c.shots.map((s) => ({ id: s.id, prompt: s.prompt, framing: s.framing, movement: s.movement, seconds: s.seconds,
          seed: s.seed ?? null, mode: s.mode || "start", video_prompt: s.video_prompt || "" })),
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
    if (s) Object.assign(shot, { stills: s.stills, chosen: s.chosen, start_frame: s.start_frame, end_frame: s.end_frame, videos: s.videos, take: s.take, pending: s.pending, full_prompt: s.full_prompt, motion_prompt: s.motion_prompt, prompt_source: s.prompt_source, video_prompt_mode: s.video_prompt_mode, approved_still: s.approved_still, approved_take: s.approved_take, stage: s.stage });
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

export { saveTimer, saving, dirty, setSaveState, editable, markDirty, mergeServer, save, flushSave, reloadProject, syncProject };
