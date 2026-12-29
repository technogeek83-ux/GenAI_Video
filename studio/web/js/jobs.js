import { $, sleep, el, api, plural, setWithClock, media, toast, confirmDialog, fill } from "./util.js";
import { state, shotNote, isActive, activeJob, video, shotsOf, locate, sceneOf, hasWork, shotStage } from "./state.js";
import { flushSave, reloadProject, syncProject } from "./save.js";
import { ws, loadProjects, updateAll } from "./board.js";
import { jobPath, modeFor } from "./shot.js";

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
  const open = shotsOf(video()).filter((s) => s.prompt.trim() && !s.videos.length && !s.pending && !activeJob(s.id, "video"));
  if (!open.length) { toast("Every shot already has a take or is being made."); return; }
  const todo = open.filter((s) => shotStage(s) === "ready");
  const waiting = open.length - todo.length;
  if (!todo.length) { toast(`None of the ${plural(open.length, "shot")} without a take is approved yet. Approve a still first (✓ under the shot), so no video try is spent on a shot that isn't ready.`, "error"); return; }
  const sceneOfShot = (s) => locate(s.id).scene;
  const noStill = todo.filter((s) => modeFor(sceneOfShot(s), s) === "text").length;
  const minutes = todo.length * 8;
  const sure = await confirmDialog({
    title: `Make ${plural(todo.length, "video")}?`,
    body: `Videos are made one at a time on the free tier, about 6 to 10 minutes each: roughly ${minutes} minutes in all, plus any wait while Agnes's queue is full.` +
      " Each shot uses the way its menu shows." +
      (noStill ? ` ${noStill} shot${noStill === 1 ? " is" : "s are"} made from text only.` : "") +
      (waiting ? ` ${plural(waiting, "shot")} not approved yet ${waiting === 1 ? "is" : "are"} left out.` : ""),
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
  if (job.kind === "prompt") { await onPromptWritten(job); return; }
  state.library = null;
  if (job.shot) delete shotNote[job.shot];
  if (state.project && job.project === state.project.id) {
    try { await syncProject(); } catch { /* the next poll will try again */ }
  }
  loadProjects();
  if (job.kind === "export" && job.result) toast("Your cut is ready.", "info", { href: media(job.result.file), label: "Download" });
  else if (job.kind === "animatic" && job.result) toast("Rough cut ready.", "info", { href: media(job.result.file), label: "Watch" });
  else if (job.kind === "chain") toast("The next shot now starts on this take's last frame.");
  else if (job.kind === "sheet") toast("Character sheet made. It is now the first cast reference.");
  else toast(`${job.label} is ready.`);
}

// The writer put a video prompt into the shot. It is text the user edits too, so take just
// that shot's prompt from the server, and keep everything else typed here.

async function onPromptWritten(job) {
  delete shotNote[job.shot];
  if (state.project && job.project === state.project.id) {
    try {
      const fresh = await api("GET", "/api/projects/" + state.project.id);
      const written = locate(job.shot, fresh).shot, local = locate(job.shot).shot;
      if (written && local) Object.assign(local, { video_prompt: written.video_prompt, video_prompt_mode: written.video_prompt_mode,
        motion_prompt: written.motion_prompt, prompt_source: written.prompt_source });
      updateAll();
    } catch (error) { toast(error.message, "error"); return; }
  }
  toast(`${job.label} is ready. It is used when you make a video in this mode.`);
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

export { startJob, counts, onWriteVideo, onWriteScene, makeStills, animateAll, onWritten, onJobFinished, handleJobs, pollLoop, renderTray };
