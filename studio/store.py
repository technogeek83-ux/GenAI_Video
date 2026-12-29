"""Project storage for the studio.

Each project is a folder under output/ holding project.json plus its images and
videos. Results of the command-line tools live in output/batch/ and, like everything else
under output/, show up in the library.

A project is a tree, the way a film crew organises one:

    project  the production's bible: character, wardrobe, look, cast references
      video  one cut you export, with its own shape (ratio) and idea
        scene  one place and time: heading, setting and light, costume change, place references
          shot  one camera setup: action, framing, movement, length, stills, takes

Ids are unique across the whole project, so a shot can be found from its id alone.
"""

import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from agnes import OUTPUT, PROJECT, REFERENCES
from agnes.client import MAX_SEED

from .errors import Invalid, NotFound, Stale

ROOT = PROJECT

RATIOS = ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9"]  # accepted by both image and video models
IMAGE_MODELS = ["agnes-image-2.5-flash", "agnes-image-2.1-flash", "agnes-image-2.0-flash"]  # all free
DEFAULT_STYLE = "Cinematic, natural skin texture, photorealistic"
MEDIA_KINDS = {".png": "image", ".jpg": "image", ".jpeg": "image", ".mp4": "video", ".webm": "video"}
MAX_UPLOAD = 10 * 1024 * 1024
MAX_REFERENCES = 5  # the video model takes at most 5 reference images
MAX_SOUNDS = 3  # and at most 3 reference sounds
PHOTO_SUFFIXES = (".png", ".jpg", ".jpeg")
SOUND_SUFFIXES = (".mp3", ".wav", ".m4a")
# How a shot can be animated. "keyframe" (older pages and saved takes) means "start".
VIDEO_MODES = ("start", "end", "start_end", "reference", "text")
MIN_TEMPO, MAX_TEMPO = 40, 240  # beats a minute, for a video's music
MAX_VIDEO_PROMPT = 2500  # characters in a written video prompt
MAX_VIDEOS, MAX_SCENES, MAX_SHOTS = 12, 30, 200  # per project; shots across all videos
ROLES = {  # what a reference photo is for, and how the prompt says so
    "face": "the person's face: keep this exact face and identity",
    "outfit": "the outfit: wear exactly this design",
    "place": "the setting: use this place",
    "style": "the look and lighting to match",
    "other": "an extra reference",
    "sheet": "the character sheet: keep this exact face, body and outfit",
    "sound": "the sound: use this audio",  # the only role for a sound file
}

# Camera language. key: (label in the studio, words in the prompt). "" means "leave it to the prompt".
FRAMINGS = {
    "": ("Auto", ""),
    "extreme-wide": ("Extreme wide", "Extreme wide shot"),
    "wide": ("Wide", "Wide shot"),
    "medium": ("Medium", "Medium shot"),
    "medium-close": ("Medium close-up", "Medium close-up"),
    "close-up": ("Close-up", "Close-up"),
    "extreme-close": ("Extreme close-up", "Extreme close-up"),
    "over-shoulder": ("Over the shoulder", "Over-the-shoulder shot"),
    "pov": ("Point of view", "Point-of-view shot"),
    "insert": ("Insert detail", "Insert shot of a detail"),
}
MOVEMENTS = {  # only in video prompts: a still can't move
    "": ("Auto", ""),
    "static": ("Locked off", "locked-off static camera"),
    "push-in": ("Push in", "slow push in toward the subject"),
    "pull-out": ("Pull out", "slow pull out revealing the space"),
    "pan-left": ("Pan left", "smooth pan left"),
    "pan-right": ("Pan right", "smooth pan right"),
    "tilt-up": ("Tilt up", "slow tilt up"),
    "tilt-down": ("Tilt down", "slow tilt down"),
    "tracking": ("Tracking", "tracking shot following the subject"),
    "orbit": ("Orbit", "slow orbit around the subject"),
    "handheld": ("Handheld", "gentle handheld movement"),
    "crane": ("Crane up", "crane shot rising up"),
}
# The writer's own words mapped to a key; first match wins, so the specific ones come first.
FRAMING_WORDS = [
    ("extreme close", "extreme-close"), ("ecu", "extreme-close"), ("extreme wide", "extreme-wide"),
    ("medium close", "medium-close"), ("mcu", "medium-close"), ("close", "close-up"),
    ("over the shoulder", "over-shoulder"), ("over-the-shoulder", "over-shoulder"), ("ots", "over-shoulder"),
    ("point of view", "pov"), ("point-of-view", "pov"), ("pov", "pov"), ("insert", "insert"), ("detail", "insert"),
    ("medium", "medium"), ("mid", "medium"), ("wide", "wide"), ("establishing", "wide"), ("long", "wide"),
]
MOVEMENT_WORDS = [
    ("push", "push-in"), ("dolly in", "push-in"), ("move in", "push-in"), ("pull", "pull-out"),
    ("dolly out", "pull-out"), ("pan left", "pan-left"), ("pan right", "pan-right"), ("pan", "pan-right"),
    ("tilt up", "tilt-up"), ("tilt down", "tilt-down"), ("track", "tracking"), ("follow", "tracking"),
    ("orbit", "orbit"), ("arc", "orbit"), ("handheld", "handheld"), ("hand-held", "handheld"),
    ("crane", "crane"), ("jib", "crane"), ("static", "static"), ("locked", "static"), ("still", "static"),
]

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
SHOT_ID = re.compile(r"^s[0-9a-z]{1,12}$")
SCENE_ID = re.compile(r"^c[0-9a-z]{1,12}$")
VIDEO_ID = re.compile(r"^v[0-9a-z]{1,12}$")


def now():
    return int(time.time())


def new_id(prefix):
    return prefix + secrets.token_hex(3)


def new_shot(shot_id, prompt="", framing="", movement=""):
    return {"id": shot_id, "prompt": prompt, "framing": framing, "movement": movement, "seconds": None,
            "stills": [], "chosen": None, "start_frame": None, "end_frame": None, "seed": None, "mode": "start",
            "video_prompt": "", "video_prompt_mode": None,
            "approved_still": None, "approved_take": None,  # the still and take you approved, by file  # a prompt the AI wrote (and the user may edit), and its mode
            "videos": [], "take": None, "pending": None}


def new_scene(scene_id, heading="", setting=""):
    return {"id": scene_id, "heading": heading, "setting": setting, "outfit": "", "references": [], "shots": []}


def new_video(video_id, title="Main cut", ratio="16:9", seconds=5):
    return {"id": video_id, "title": title, "idea": "", "ratio": ratio, "seconds": seconds, "scenes": [],
            "music": None, "tempo": None, "beats_per_bar": 4}  # a music track, and its tempo for the bar grid


def text(value, field, limit):
    if not isinstance(value, str):
        raise Invalid(f"{field} must be text")
    if len(value) > limit:
        raise Invalid(f"{field} is too long (limit {limit} characters)")
    return value.strip()


def seconds_value(value, field="length", allow_none=False):
    if value is None and allow_none:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 4 <= value <= 12:
        raise Invalid(f"{field} must be 4 to 12 seconds")
    return value


# ---- walking the tree --------------------------------------------------------------


def project_stills(project):
    """Every still on every shot of the project: {file: (shot id, index)}, in tree order."""
    found = {}
    for _, _, shot in iter_shots(project):
        for index, still in enumerate(shot["stills"]):
            found.setdefault(still["file"], (shot["id"], index))
    return found


def iter_shots(project):
    """Every (video, scene, shot), in cut order."""
    for video in project["videos"]:
        for scene in video["scenes"]:
            for shot in scene["shots"]:
                yield video, scene, shot


def locate(project, sid):
    """(video, scene, shot) for a shot id, or (None, None, None)."""
    for found in iter_shots(project):
        if found[2]["id"] == sid:
            return found
    return None, None, None


def video_of(project, vid):
    return next((video for video in project["videos"] if video["id"] == vid), None)


def shot_number(video, sid):
    """'2.3' for the third shot of the second scene, the way a slate reads."""
    for s_index, scene in enumerate(video["scenes"], 1):
        for t_index, shot in enumerate(scene["shots"], 1):
            if shot["id"] == sid:
                return f"{s_index}.{t_index}"
    return "?"


def shot_seconds(video, shot):
    return shot["seconds"] or video["seconds"]


def chosen_take(shot):
    """The video of a shot that goes into the cut: the chosen take, else the newest."""
    if not shot["videos"]:
        return None
    take = shot["take"]
    return shot["videos"][take if take is not None and take < len(shot["videos"]) else -1]


# ---- prompts -----------------------------------------------------------------------


def _sentence(part):
    return part.strip().rstrip(".").strip()


def compose_prompt(project, scene, shot, motion=False):
    """The full text sent to Agnes, each layer written once.

    Character, the shot's action, the scene's setting, framing, (for video) camera
    movement, the project's look, then the wardrobe: the scene's costume if it has one,
    else the project's outfit, worded so every shot keeps exactly the same design.
    """
    story = project["story"]
    framing = FRAMINGS.get(shot["framing"], FRAMINGS[""])[1]
    movement = MOVEMENTS.get(shot["movement"], MOVEMENTS[""])[1] if motion else ""
    parts = [story["character"], shot["prompt"]]
    if scene["setting"].strip():
        parts.append("Setting: " + _sentence(scene["setting"]))
    parts += [framing, f"Camera: {movement}" if movement else "", story["style"]]
    result = ". ".join(_sentence(p) for p in parts if _sentence(p))
    outfit = _sentence(scene["outfit"]) or _sentence(story["outfit"])
    if outfit:
        result += f". Outfit, exactly the same design in every shot: {outfit}"
    return result + "." if result else ""


def chosen_still(shot):
    """The file of the shot's chosen still, or None."""
    index = shot["chosen"]
    return shot["stills"][index]["file"] if index is not None and 0 <= index < len(shot["stills"]) else None


def shot_stage(shot):
    """Where a shot is: "empty", "still", "ready" (its chosen still approved, or a written prompt
    for a shot with no still), "take", or "approved" (its take in the cut approved). An approval
    is of a file, so choosing another still or take drops it by itself."""
    take = chosen_take(shot)
    if take and shot.get("approved_take") == take["file"]:
        return "approved"
    if take:
        return "take"
    still = chosen_still(shot)
    if still and shot.get("approved_still") == still:
        return "ready"
    if not still and shot.get("video_prompt", "").strip():
        return "ready"
    return "still" if still else "empty"


def video_prompt_for(project, scene, shot, mode):
    """(text, source) for a video in this mode: the shot's own video prompt when the AI wrote it for
    this mode, or the user typed it (no mode) ("written"); else the built one ("built", or "stale"
    when the AI wrote one for another mode)."""
    written = shot.get("video_prompt", "").strip()
    if written and shot.get("video_prompt_mode") in (None, mode):
        return written, "written"
    return compose_prompt(project, scene, shot, motion=True), "stale" if written else "built"


def reference_phrases(references, label, first=1):
    """["image 1 is the person's face...", ...]. label(n) names image n, e.g. "image 2" or "<Picture 2>"."""
    return [f"{label(number)} is {ROLES.get(ref['role'], ROLES['other'])}" for number, ref in enumerate(references, first)]


def reference_note(references, label):
    """One sentence telling the model what each reference image is, or "" if there are none."""
    phrases = reference_phrases(references, label)
    return "Reference images: " + "; ".join(phrases) + ". " if phrases else ""


def shot_references(project, scene, limit=MAX_REFERENCES, kind="photo"):
    """(references for this shot, how many were left out): the cast first, then the scene's,
    only photos or only sounds (`kind`), at most `limit` of them (a still takes fewer than a
    video: see FREE_IMAGE_REFS)."""
    combined = []
    for ref in project["references"] + scene["references"]:
        if reference_kind(ref["file"]) == kind and all(r["file"] != ref["file"] for r in combined):
            combined.append(ref)
    return combined[:limit], max(0, len(combined) - limit)


def camera_key(words, table):
    """Map the writer's words ("Slow push-in") to a camera key, or "" if nothing matches."""
    lowered = (words or "").lower()
    return next((key for word, key in table if re.search(rf"\b{re.escape(word)}", lowered)), "")


def sniff_sound(data):
    """'mp3', 'wav' or 'm4a' from the first bytes of a file, else None."""
    if data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[4:8] == b"ftyp":
        return "m4a"
    return None


def reference_kind(file):
    """'sound' for an audio file, else 'photo'."""
    return "sound" if str(file).lower().endswith(SOUND_SUFFIXES) else "photo"


def sniff_image(data):
    """'png' or 'jpg' from the first bytes of a file, else None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    return None


class Store:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.output = self.root / OUTPUT.relative_to(PROJECT)
        self.refs = self.root / REFERENCES.relative_to(PROJECT)
        self.lock = threading.RLock()

    # ---- paths ----------------------------------------------------------------

    def rel(self, path):
        return Path(path).resolve().relative_to(self.root.resolve()).as_posix()

    def resolve_media(self, rel):
        """Absolute path for a project-relative media path, or Invalid. Only output/ and input/references/."""
        if not isinstance(rel, str) or not rel or "\x00" in rel:
            raise Invalid("not a valid file path")
        path = (self.root / rel).resolve()
        for base in (self.output.resolve(), self.refs.resolve()):
            if path.is_relative_to(base) and path.is_file():
                return path
        raise Invalid("that file is not available")

    def folder(self, pid):
        if not isinstance(pid, str) or not SLUG.match(pid):
            raise NotFound("project not found")
        path = self.output / pid
        if not (path / "project.json").is_file():
            raise NotFound("project not found")
        return path

    # ---- projects -------------------------------------------------------------

    @staticmethod
    def slugify(title):
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-")
        return slug or "project"

    def _load(self, folder):
        with open(folder / "project.json", encoding="utf-8") as f:
            project = json.load(f)
        # Fill anything missing, so older or hand-edited files still open.
        project.setdefault("title", folder.name)
        project.setdefault("created", now())
        project.setdefault("rev", 0)  # counts changes to the text and order; media and job state don't count
        settings = project.setdefault("settings", {})
        settings.setdefault("seconds", 5)
        settings.setdefault("ratio", "16:9")
        settings.setdefault("image_model", IMAGE_MODELS[0])
        story = project.setdefault("story", {})
        for field, default in (("character", ""), ("outfit", ""), ("style", DEFAULT_STYLE)):
            story.setdefault(field, default)
        legacy = project.pop("reference", None)  # older projects had one reference photo
        project.setdefault("references", [{"file": legacy, "role": "face"}] if legacy else [])
        if "videos" not in project:  # older projects were one flat list of shots
            video = new_video("v1", "Main cut", settings["ratio"], settings["seconds"])
            video["idea"] = story.get("idea", "")
            scene = new_scene("c1", "Scene 1")
            scene["shots"] = project.get("shots", [])
            video["scenes"] = [scene]
            project["videos"] = [video]
        project.pop("shots", None)
        story.pop("idea", None)
        for video in project["videos"]:
            for field, default in (("title", "Untitled video"), ("idea", ""), ("ratio", settings["ratio"]),
                                   ("seconds", settings["seconds"]), ("scenes", []), ("music", None), ("tempo", None),
                                   ("beats_per_bar", 4)):
                video.setdefault(field, default)
            for scene in video["scenes"]:
                for field, default in (("heading", ""), ("setting", ""), ("outfit", ""), ("references", []), ("shots", [])):
                    scene.setdefault(field, default)
                for shot in scene["shots"]:
                    end = shot.pop("end", None)  # older projects: an index into the shot's own stills
                    stills = shot.get("stills", [])
                    if (isinstance(end, int) and not isinstance(end, bool) and 0 <= end < len(stills)
                            and not shot.get("end_frame")):
                        shot["end_frame"] = stills[end]["file"]
                    for field, default in new_shot("").items():
                        shot.setdefault(field, default if not isinstance(default, list) else [])
        project["id"] = folder.name
        return project

    def get(self, pid):
        with self.lock:
            return self._load(self.folder(pid))

    def save(self, pid, project):
        with self.lock:
            folder = self.folder(pid)
            temp = folder / "project.json.tmp"
            temp.write_text(json.dumps(project, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, folder / "project.json")  # a crash can't leave half a file

    def mutate(self, pid, change):
        """Load, change and save a project as one step, so edits and finished jobs can't clash."""
        with self.lock:
            project = self.get(pid)
            change(project)
            self.save(pid, project)
            return project

    def create(self, title, ratio="16:9"):
        title = text(title, "title", 120) or "Untitled project"
        if ratio not in RATIOS:
            raise Invalid("unsupported aspect ratio")
        with self.lock:
            self.output.mkdir(parents=True, exist_ok=True)
            base = self.slugify(title)
            slug, number = base, 1
            while (self.output / slug).exists():
                number += 1
                slug = f"{base}-{number}"
            folder = self.output / slug
            (folder / "images").mkdir(parents=True)
            (folder / "videos").mkdir()
            video = new_video(new_id("v"), "Main cut", ratio)
            video["scenes"] = [new_scene(new_id("c"), "Scene 1")]
            project = {"title": title, "created": now(), "settings": {"ratio": ratio}, "videos": [video]}
            (folder / "project.json").write_text(json.dumps(project), encoding="utf-8")
            project = self._load(folder)
            self.save(slug, project)
            return project

    def list_projects(self):
        summaries = []
        if self.output.is_dir():
            for folder in self.output.iterdir():
                if folder.name[0] in "._" or not (folder / "project.json").is_file():
                    continue
                try:
                    project = self._load(folder)
                except (OSError, ValueError):
                    continue
                thumb, shots = None, 0
                for _, _, shot in iter_shots(project):
                    shots += 1
                    if not thumb and shot["chosen"] is not None and shot["chosen"] < len(shot["stills"]):
                        thumb = shot["stills"][shot["chosen"]]["file"]
                summaries.append({
                    "id": folder.name, "title": project["title"], "videos": len(project["videos"]),
                    "shots": shots, "updated": int((folder / "project.json").stat().st_mtime), "thumb": thumb,
                })
        return sorted(summaries, key=lambda s: -s["updated"])

    # ---- edits from the browser -----------------------------------------------

    def _references(self, incoming, field="references"):
        """At most MAX_REFERENCES photos and MAX_SOUNDS sounds. A sound has the role "sound",
        and only a sound may have it."""
        if not isinstance(incoming, list) or len(incoming) > MAX_REFERENCES + MAX_SOUNDS:
            raise Invalid(f"choose at most {MAX_REFERENCES} photos and {MAX_SOUNDS} sounds as {field}")
        refs = []
        for item in incoming:
            if not isinstance(item, dict) or item.get("role", "other") not in ROLES:
                raise Invalid("a reference needs a file and a role")
            path = self.resolve_media(item.get("file"))
            role, suffix = item.get("role", "other"), path.suffix.lower()
            if role == "sound" and suffix not in SOUND_SUFFIXES:
                raise Invalid("a sound must be an MP3, WAV or M4A file")
            if role != "sound" and suffix not in PHOTO_SUFFIXES:
                raise Invalid("a reference photo must be a PNG or JPG image" if suffix not in SOUND_SUFFIXES
                              else "a sound file needs the role \"sound\"")
            rel = self.rel(path)
            if any(r["file"] == rel for r in refs):
                raise Invalid("the same file is listed twice")
            refs.append({"file": rel, "role": role})
        sounds = sum(1 for r in refs if r["role"] == "sound")
        if len(refs) - sounds > MAX_REFERENCES or sounds > MAX_SOUNDS:
            raise Invalid(f"choose at most {MAX_REFERENCES} photos and {MAX_SOUNDS} sounds as {field}")
        return refs

    @staticmethod
    def _items(incoming, pattern, what, limit, seen):
        """Check a list of {id: ...} from the browser: valid, unique ids across the project."""
        if not isinstance(incoming, list) or len(incoming) > limit:
            raise Invalid(f"{what}s must be a list of at most {limit}")
        for item in incoming:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not pattern.match(item["id"]):
                raise Invalid(f"a {what} has an invalid id")
            if item["id"] in seen:
                raise Invalid(f"duplicate {what} id")
            seen.add(item["id"])
        return incoming

    def _videos(self, project, incoming):
        """Rebuild the tree from the browser's order and text. Media and job state stay the server's:
        they are reattached by id, so a shot moved to another scene or video keeps its stills and takes."""
        old_videos = {v["id"]: v for v in project["videos"]}
        old_scenes = {c["id"]: c for v in project["videos"] for c in v["scenes"]}
        old_shots = {s["id"]: s for _, _, s in iter_shots(project)}
        seen, scene_count, shot_count = set(), 0, 0
        videos = []
        for item in self._items(incoming, VIDEO_ID, "video", MAX_VIDEOS, seen):
            video = old_videos.get(item["id"]) or new_video(item["id"], ratio=project["settings"]["ratio"],
                                                            seconds=project["settings"]["seconds"])
            if "title" in item:
                video["title"] = text(item["title"], "video title", 120) or "Untitled video"
            if "idea" in item:
                video["idea"] = text(item["idea"], "idea", 4000)
            if "ratio" in item:
                if item["ratio"] not in RATIOS:
                    raise Invalid("unsupported aspect ratio")
                video["ratio"] = item["ratio"]
            if "seconds" in item:
                video["seconds"] = seconds_value(item["seconds"], "default shot length")
            if "music" in item:
                music = item["music"]
                if music is not None and (reference_kind(self.rel(self.resolve_media(music))) != "sound"):
                    raise Invalid("the music must be an MP3, WAV or M4A file")
                video["music"] = music and self.rel(self.resolve_media(music))
            if "tempo" in item:
                tempo = item["tempo"]
                if tempo is not None and (not isinstance(tempo, (int, float)) or isinstance(tempo, bool) or not MIN_TEMPO <= tempo <= MAX_TEMPO):
                    raise Invalid(f"the tempo is {MIN_TEMPO} to {MAX_TEMPO} beats a minute, or empty")
                video["tempo"] = tempo and round(float(tempo), 1)
            if "beats_per_bar" in item:
                beats = item["beats_per_bar"]
                if not isinstance(beats, int) or isinstance(beats, bool) or not 2 <= beats <= 12:
                    raise Invalid("a bar has 2 to 12 beats")
                video["beats_per_bar"] = beats
            scenes = []
            for c_item in self._items(item.get("scenes", []), SCENE_ID, "scene", MAX_SCENES, seen):
                scene_count += 1
                scene = old_scenes.get(c_item["id"]) or new_scene(c_item["id"])
                for field, limit in (("heading", 200), ("setting", 1500), ("outfit", 1500)):
                    if field in c_item:
                        scene[field] = text(c_item[field], f"scene {field}", limit)
                if "references" in c_item:
                    scene["references"] = self._references(c_item["references"], "scene reference photos")
                shots = []
                for s_item in self._items(c_item.get("shots", []), SHOT_ID, "shot", MAX_SHOTS, seen):
                    shot_count += 1
                    shot = old_shots.get(s_item["id"]) or new_shot(s_item["id"])
                    if "prompt" in s_item:
                        shot["prompt"] = text(s_item["prompt"], "prompt", 4000)
                    if "framing" in s_item:
                        if s_item["framing"] not in FRAMINGS:
                            raise Invalid("unknown framing")
                        shot["framing"] = s_item["framing"]
                    if "movement" in s_item:
                        if s_item["movement"] not in MOVEMENTS:
                            raise Invalid("unknown camera movement")
                        shot["movement"] = s_item["movement"]
                    if "seconds" in s_item:
                        shot["seconds"] = seconds_value(s_item["seconds"], "shot length", allow_none=True)
                    if "seed" in s_item:
                        seed = s_item["seed"]
                        if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)
                                                 or not 0 <= seed <= MAX_SEED):
                            raise Invalid(f"a seed is a whole number from 0 to {MAX_SEED}, or empty")
                        shot["seed"] = seed
                    if "mode" in s_item:
                        if s_item["mode"] not in VIDEO_MODES:
                            raise Invalid("unknown video mode")
                        shot["mode"] = s_item["mode"]
                    if "video_prompt" in s_item:  # the mode it was written for is set only by the writer job
                        shot["video_prompt"] = text(s_item["video_prompt"], "video prompt", MAX_VIDEO_PROMPT)
                        if not shot["video_prompt"]:
                            shot["video_prompt_mode"] = None
                    shots.append(shot)
                scene["shots"] = shots
                scenes.append(scene)
            video["scenes"] = scenes
            videos.append(video)
        if scene_count > MAX_SCENES or shot_count > MAX_SHOTS:
            raise Invalid(f"a project holds at most {MAX_SCENES} scenes and {MAX_SHOTS} shots")
        if not videos:
            raise Invalid("a project needs at least one video")
        return videos

    def update_editable(self, pid, data):
        """Apply what the browser may change. Media and job state are never taken from the browser.

        With "rev", the edit is refused (Stale) unless it was made on the current revision, so a
        window holding an older copy can't overwrite newer work, such as shots the AI just wrote.
        """
        if not isinstance(data, dict):
            raise Invalid("expected an object")

        def change(project):
            if "rev" in data and data["rev"] != project["rev"]:
                raise Stale("This project was changed in another window or by the AI writer.")
            project["rev"] += 1
            if "title" in data:
                project["title"] = text(data["title"], "title", 120) or project["title"]
            if "settings" in data:
                s = data["settings"]
                if not isinstance(s, dict):
                    raise Invalid("settings must be an object")
                if "ratio" in s:
                    if s["ratio"] not in RATIOS:
                        raise Invalid("unsupported aspect ratio")
                    project["settings"]["ratio"] = s["ratio"]
                if "seconds" in s:
                    project["settings"]["seconds"] = seconds_value(s["seconds"])
                if "image_model" in s:
                    if s["image_model"] not in IMAGE_MODELS:
                        raise Invalid("unsupported image model")
                    project["settings"]["image_model"] = s["image_model"]
            if "story" in data:
                s = data["story"]
                if not isinstance(s, dict):
                    raise Invalid("story must be an object")
                for field, limit in (("character", 1500), ("outfit", 1500), ("style", 500)):
                    if field in s:
                        project["story"][field] = text(s[field], field, limit)
            if "references" in data:
                project["references"] = self._references(data["references"])
            if "videos" in data:
                project["videos"] = self._videos(project, data["videos"])

        return self.mutate(pid, change)

    def apply_breakdown(self, pid, vid, cid, outfit, scenes):
        """Put a written breakdown into the project: all of a video's scenes, or with cid one scene's shots.

        scenes: [{"heading", "setting", "shots": [{"prompt", "framing", "movement"}]}]. Returns the
        number of shots written. Ids are made here, once, so every open window sees the same shots.
        """
        def change(project):
            video = video_of(project, vid)
            if not video:
                raise NotFound("That video was removed.")
            make = [[new_shot(new_id("s"), s["prompt"], s["framing"], s["movement"]) for s in c["shots"]] for c in scenes]
            if cid:
                scene = next((c for c in video["scenes"] if c["id"] == cid), None)
                if not scene:
                    raise NotFound("That scene was removed.")
                scene["shots"] = make[0] if make else []
                if not scene["setting"].strip() and scenes:
                    scene["setting"] = scenes[0]["setting"]
            else:
                video["scenes"] = []
                for number, (written, shots) in enumerate(zip(scenes, make), 1):
                    scene = new_scene(new_id("c"), written["heading"] or f"Scene {number}", written["setting"])
                    scene["shots"] = shots
                    video["scenes"].append(scene)
            if outfit and not project["story"]["outfit"].strip():
                project["story"]["outfit"] = outfit
            project["rev"] += 1
            counts.append(sum(len(shots) for shots in make))

        counts = []
        self.mutate(pid, change)
        return counts[0]

    def trash(self, pid):
        with self.lock:
            folder = self.folder(pid)
            destination = self.output / "_trash" / f"{pid}-{time.strftime('%Y%m%d-%H%M%S')}"
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(folder), str(destination))

    # ---- library and references -----------------------------------------------

    def library(self, limit=3000):
        titles, items = {}, []
        if self.output.is_dir():
            for path in self.output.rglob("*"):
                rel = path.relative_to(self.output)
                if any(part[0] in "._" for part in rel.parts):
                    continue
                kind = MEDIA_KINDS.get(path.suffix.lower())
                if not kind or not path.is_file():
                    continue
                parts = rel.parts[1:] if rel.parts[0] == "batch" else rel.parts  # command-line results
                folder = parts[0] if len(parts) > 1 else ""
                if folder not in titles:
                    try:
                        titles[folder] = self._load(self.output / folder)["title"]
                    except (OSError, ValueError):
                        titles[folder] = folder
                stat = path.stat()
                items.append({"path": self.rel(path), "kind": kind, "name": path.name, "folder": folder,
                              "title": titles[folder], "size": stat.st_size, "mtime": int(stat.st_mtime)})
        items.sort(key=lambda i: -i["mtime"])
        return items[:limit]

    def references(self):
        found = []
        if self.refs.is_dir():
            for path in self.refs.iterdir():
                if path.suffix.lower() in PHOTO_SUFFIXES + SOUND_SUFFIXES and path.is_file():
                    found.append({"path": self.rel(path), "name": path.name, "kind": reference_kind(path.name),
                                  "mtime": int(path.stat().st_mtime)})
        return sorted(found, key=lambda r: -r["mtime"])

    def save_reference(self, filename, data):
        if len(data) > MAX_UPLOAD:
            raise Invalid("that file is larger than 10 MB")
        kind = sniff_image(data) or sniff_sound(data)
        if not kind:
            raise Invalid("only PNG and JPG images, or MP3, WAV and M4A sounds, can be used as a reference")
        stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(filename or "image").stem)[:30].strip("-") or "image"
        self.refs.mkdir(parents=True, exist_ok=True)
        base = f"ref-{time.strftime('%Y%m%d-%H%M%S')}-{stem}"
        for number in range(1, 1000):  # two uploads in the same second must not share a file
            path = self.refs / (base + (f"-{number}" if number > 1 else "") + f".{kind}")
            try:
                with open(path, "xb") as f:
                    f.write(data)
                return self.rel(path)
            except FileExistsError:
                continue
        raise Invalid("could not find a free file name for that upload")
