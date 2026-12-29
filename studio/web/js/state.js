import { api, newId, media } from "./util.js";

const RATIO_NAMES = {
  "16:9": "Widescreen 16:9", "9:16": "Vertical 9:16", "4:3": "Classic 4:3",
  "3:4": "Portrait 3:4", "1:1": "Square 1:1", "21:9": "Cinema 21:9",
};

const MODELS = ["agnes-image-2.5-flash", "agnes-image-2.1-flash", "agnes-image-2.0-flash"];

const ROLES = { face: "Face", outfit: "Outfit", sheet: "Character sheet", place: "Place", style: "Look", other: "Other" };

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

const shotView = {}; // per shot: which media is on stage

const shotNote = {}; // per shot: last error to show

const isActive = (job) => job.state === "queued" || job.state === "running";

const activeJob = (key, kind) =>
  state.jobs.find((j) => isActive(j) && state.project && j.project === state.project.id && j.shot === key && (!kind || j.kind === kind));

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

// Where a shot is, the same rule as the server's shot_stage: an approval is of a file, so
// choosing another still or take drops it by itself.
function shotStage(shot) {
  const take = takeOf(shot), still = shot.stills.length ? shot.stills[shot.chosen ?? shot.stills.length - 1].file : null;
  if (take != null && shot.approved_take === shot.videos[take].file) return "approved";
  if (take != null) return "take";
  if (still && shot.approved_still === still) return "ready";
  if (!still && (shot.video_prompt || "").trim()) return "ready";
  return still ? "still" : "empty";
}

const emptyShot = (fields = {}) => ({
  id: newId("s"), prompt: "", framing: "", movement: "", seconds: null, seed: null, mode: "start", video_prompt: "", video_prompt_mode: null,
  approved_still: null, approved_take: null, stills: [], chosen: null, start_frame: null, end_frame: null, videos: [], take: null, pending: null, ...fields,
});

const emptyScene = (fields = {}) => ({ id: newId("c"), heading: "", setting: "", outfit: "", references: [], shots: [], ...fields });

const hasWork = (shots) => shots.some((s) => s.prompt.trim() || s.stills.length || s.videos.length);

export { RATIO_NAMES, MODELS, ROLES, MAX_PHOTOS, MAX_SOUNDS, FREE_STILL_PHOTOS, isSound, VIDEO_MODES, FALLBACK_CAMERA, state, shotView, shotNote, isActive, activeJob, video, shotsOf, allShots, locate, shotOf, sceneOf, lengthOf, runtimeOf, takeOf, shotStage, emptyShot, emptyScene, hasWork };
