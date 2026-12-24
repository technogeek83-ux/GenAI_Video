import { $, el, icon, api, media, toast } from "./util.js";
import { ROLES, MAX_PHOTOS, MAX_SOUNDS, FREE_STILL_PHOTOS, isSound, state, sceneOf } from "./state.js";
import { markDirty } from "./save.js";
import { ws, updateAll } from "./board.js";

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

export { castTarget, placeTarget, countKind, listFull, shotRefs, renderRefList, renderCastRefs, openRefDialog, setReference, uploadReference };
