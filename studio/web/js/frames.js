import { el, media } from "./util.js";
import { state, video } from "./state.js";
import { choose } from "./shot.js";

// A shot's video start and end frames can be any still in the project. The tree lists them all,
// Video › Scene › Shot › stills; it is built only while its box is open.

const openBranches = new Map(); // per shot: keys of the tree branches left open

// Where a still lives: {video, scene, shot, n ("1.2"), index}, or null when no shot holds it.
function findStill(project, file) {
  for (const v of project.videos) {
    for (const [ci, scene] of v.scenes.entries()) {
      for (const [si, shot] of scene.shots.entries()) {
        const index = shot.stills.findIndex((still) => still.file === file);
        if (index >= 0) return { video: v, scene, shot, n: `${ci + 1}.${si + 1}`, index };
      }
    }
  }
  return null;
}

const ownStill = (shot) =>
  (shot.stills.length ? shot.stills[shot.chosen != null && shot.chosen < shot.stills.length ? shot.chosen : shot.stills.length - 1].file : null);

// The file a start-frame video begins on: the chosen start frame, else the shot's own still.
const startFile = (shot) => shot.start_frame || ownStill(shot);

function frameLabel(project, file, shotId) {
  const at = findStill(project, file);
  if (!at) return "a still no longer on a shot";
  if (at.shot.id === shotId) return `this shot's still ${at.index + 1}`;
  const where = at.video.id === video().id ? "" : `${at.video.title} `;
  return `${where}shot ${at.n} still ${at.index + 1}`;
}

function tile(shotId, shot, file, badge, note) {
  const pick = (kind, label, on) => {
    const button = el("button", { class: "btn ghost small", type: "button" }, on ? "Clear" : label);
    button.addEventListener("click", () => choose(shotId, kind, null, on ? null : file));
    return button;
  };
  const isStart = shot.start_frame === file, isEnd = shot.end_frame === file;
  return el("div", { class: "frame-tile" },
    el("span", { class: "thumb", "data-badge": badge || null }, el("img", { src: media(file), alt: "", loading: "lazy" })),
    note ? el("span", { class: "frame-note" }, note) : null,
    el("span", { class: "frame-buttons" }, pick("start_frame", "Start", isStart), pick("end_frame", "End", isEnd)));
}

function branch(shotId, key, label, kids, open) {
  const opened = openBranches.get(shotId);
  const node = el("details", { class: "frame-branch", open: opened ? opened.has(key) : open },
    el("summary", {}, label), ...kids);
  node.addEventListener("toggle", () => {
    const keys = openBranches.get(shotId) || new Set();
    if (node.open) keys.add(key); else keys.delete(key);
    openBranches.set(shotId, keys);
  });
  return node;
}

function buildTree(shotId, shot) {
  const project = state.project, start = startFile(shot);
  const badgeOf = (file) => (file === start ? "S" : "") + (file === shot.end_frame ? "E" : "");
  const rows = [];
  for (const [which, file] of [["Start", shot.start_frame], ["End", shot.end_frame]]) {
    if (file && !findStill(project, file)) rows.push(el("p", { class: "frame-orphan" }, `${which} frame (no longer on a shot)`), tile(shotId, shot, file, badgeOf(file)));
  }
  for (const v of project.videos) {
    const scenes = [];
    let here = false;
    v.scenes.forEach((scene, ci) => {
      const shots = [];
      let sceneHere = false;
      scene.shots.forEach((other, si) => {
        if (!other.stills.length) return;
        const mine = other.id === shotId;
        sceneHere = sceneHere || mine;
        const tiles = other.stills.map((still, i) => {
          const fallback = mine && !shot.start_frame && still.file === start;
          return tile(shotId, shot, still.file, badgeOf(still.file), fallback ? "(the shot's own still)" : "");
        });
        shots.push(branch(shotId, `s:${other.id}`, `Shot ${ci + 1}.${si + 1}` + (mine ? " (this shot)" : ""),
          [el("div", { class: "frame-grid" }, tiles)], mine));
      });
      if (shots.length) scenes.push(branch(shotId, `c:${scene.id}`, `Scene ${ci + 1}${scene.heading ? " · " + scene.heading : ""}`, shots, sceneHere));
      here = here || sceneHere;
    });
    if (scenes.length) rows.push(branch(shotId, `v:${v.id}`, v.title, scenes, here));
  }
  if (!rows.length) rows.push(el("p", { class: "hint" }, "No stills in the project yet."));
  return rows;
}

// Fill the summary every time; the tree only while the box is open.
function renderFrames(details, shotId, shot) {
  const project = state.project, start = startFile(shot);
  details.querySelector("summary").textContent =
    `Frames: start ${start ? frameLabel(project, start, shotId) : "none"} · end ${shot.end_frame ? frameLabel(project, shot.end_frame, shotId) : "none"}`;
  const holder = details.querySelector(".frame-tree");
  if (details.open) holder.replaceChildren(...buildTree(shotId, shot));
  else holder.replaceChildren();
}

export { findStill, startFile, frameLabel, renderFrames };
