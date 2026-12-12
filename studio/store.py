"""Project storage for the studio.

Each project is a folder under output/ holding project.json plus its images and
videos. Results of the command-line tools live in output/batch/ and, like everything else
under output/, show up in the library.
"""

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from agnes import OUTPUT, PROJECT, REFERENCES

from .errors import Invalid, NotFound

ROOT = PROJECT

RATIOS = ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9"]  # accepted by both image and video models
IMAGE_MODELS = ["agnes-image-2.5-flash", "agnes-image-2.1-flash", "agnes-image-2.0-flash"]  # all free
DEFAULT_STYLE = "Cinematic, natural skin texture, photorealistic"
MEDIA_KINDS = {".png": "image", ".jpg": "image", ".jpeg": "image", ".mp4": "video", ".webm": "video"}
MAX_UPLOAD = 10 * 1024 * 1024
MAX_REFERENCES = 5  # the video model takes at most 5 reference images
ROLES = {  # what a reference photo is for, and how the prompt says so
    "face": "the person's face: keep this exact face and identity",
    "outfit": "the outfit: wear exactly this design",
    "place": "the setting: use this place",
    "style": "the look and lighting to match",
    "other": "an extra reference",
}

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
SHOT_ID = re.compile(r"^s[0-9a-z]{1,12}$")


def now():
    return int(time.time())


def new_shot(shot_id, prompt=""):
    return {"id": shot_id, "prompt": prompt, "stills": [], "chosen": None, "videos": [], "pending": None}


def text(value, field, limit):
    if not isinstance(value, str):
        raise Invalid(f"{field} must be text")
    if len(value) > limit:
        raise Invalid(f"{field} is too long (limit {limit} characters)")
    return value.strip()


def compose_prompt(project, shot):
    """The full text sent to Agnes: character, shot, style, then the shared outfit."""
    story = project["story"]
    parts = [p.strip().rstrip(".") for p in (story["character"], shot["prompt"], story["style"]) if p.strip()]
    result = ". ".join(parts)
    if story["outfit"].strip():
        result += f". Outfit, exactly the same design in every shot: {story['outfit'].strip().rstrip('.')}"
    return result + "." if result else ""


def reference_phrases(references, label, first=1):
    """["image 1 is the person's face...", ...]. label(n) names image n, e.g. "image 2" or "<Picture 2>"."""
    return [f"{label(number)} is {ROLES.get(ref['role'], ROLES['other'])}" for number, ref in enumerate(references, first)]


def reference_note(references, label):
    """One sentence telling the model what each reference image is, or "" if there are none."""
    phrases = reference_phrases(references, label)
    return "Reference images: " + "; ".join(phrases) + ". " if phrases else ""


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
        settings = project.setdefault("settings", {})
        settings.setdefault("seconds", 5)
        settings.setdefault("ratio", "16:9")
        settings.setdefault("image_model", IMAGE_MODELS[0])
        story = project.setdefault("story", {})
        for field, default in (("idea", ""), ("character", ""), ("outfit", ""), ("style", DEFAULT_STYLE)):
            story.setdefault(field, default)
        legacy = project.pop("reference", None)  # older projects had one reference photo
        project.setdefault("references", [{"file": legacy, "role": "face"}] if legacy else [])
        project.setdefault("shots", [])
        for shot in project["shots"]:
            for field, default in (("prompt", ""), ("stills", []), ("chosen", None), ("videos", []), ("pending", None)):
                shot.setdefault(field, default)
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
            project = {"title": title, "created": now(), "settings": {"ratio": ratio}, "shots": []}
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
                thumb = None
                for shot in project["shots"]:
                    if shot["chosen"] is not None and shot["chosen"] < len(shot["stills"]):
                        thumb = shot["stills"][shot["chosen"]]["file"]
                        break
                summaries.append({
                    "id": folder.name, "title": project["title"], "shots": len(project["shots"]),
                    "updated": int((folder / "project.json").stat().st_mtime), "thumb": thumb,
                })
        return sorted(summaries, key=lambda s: -s["updated"])

    def update_editable(self, pid, data):
        """Apply what the browser may change. Media and job state are never taken from the browser."""
        if not isinstance(data, dict):
            raise Invalid("expected an object")

        def change(project):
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
                    if not isinstance(s["seconds"], int) or isinstance(s["seconds"], bool) or not 4 <= s["seconds"] <= 12:
                        raise Invalid("length must be 4 to 12 seconds")
                    project["settings"]["seconds"] = s["seconds"]
                if "image_model" in s:
                    if s["image_model"] not in IMAGE_MODELS:
                        raise Invalid("unsupported image model")
                    project["settings"]["image_model"] = s["image_model"]
            if "story" in data:
                s = data["story"]
                if not isinstance(s, dict):
                    raise Invalid("story must be an object")
                for field, limit in (("idea", 4000), ("character", 1500), ("outfit", 1500), ("style", 500)):
                    if field in s:
                        project["story"][field] = text(s[field], field, limit)
            if "references" in data:
                incoming = data["references"]
                if not isinstance(incoming, list) or len(incoming) > MAX_REFERENCES:
                    raise Invalid(f"choose at most {MAX_REFERENCES} reference photos")
                refs = []
                for item in incoming:
                    if not isinstance(item, dict) or item.get("role", "other") not in ROLES:
                        raise Invalid("a reference photo needs a file and a role")
                    path = self.resolve_media(item.get("file"))
                    if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                        raise Invalid("a reference must be a PNG or JPG image")
                    rel = self.rel(path)
                    if any(r["file"] == rel for r in refs):
                        raise Invalid("the same photo is listed twice")
                    refs.append({"file": rel, "role": item.get("role", "other")})
                project["references"] = refs
            if "shots" in data:
                incoming = data["shots"]
                if not isinstance(incoming, list) or len(incoming) > 40:
                    raise Invalid("shots must be a list of at most 40")
                existing = {shot["id"]: shot for shot in project["shots"]}
                shots, seen = [], set()
                for item in incoming:
                    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not SHOT_ID.match(item["id"]):
                        raise Invalid("a shot has an invalid id")
                    if item["id"] in seen:
                        raise Invalid("duplicate shot id")
                    seen.add(item["id"])
                    shot = existing.get(item["id"]) or new_shot(item["id"])
                    if "prompt" in item:
                        shot["prompt"] = text(item["prompt"], "prompt", 4000)
                    shots.append(shot)
                project["shots"] = shots

        return self.mutate(pid, change)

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
                if path.suffix.lower() in (".png", ".jpg", ".jpeg") and path.is_file():
                    found.append({"path": self.rel(path), "name": path.name, "mtime": int(path.stat().st_mtime)})
        return sorted(found, key=lambda r: -r["mtime"])

    def save_reference(self, filename, data):
        if len(data) > MAX_UPLOAD:
            raise Invalid("that image is larger than 10 MB")
        kind = sniff_image(data)
        if not kind:
            raise Invalid("only PNG and JPG images can be used as a reference")
        stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(filename or "image").stem)[:30].strip("-") or "image"
        self.refs.mkdir(parents=True, exist_ok=True)
        path = self.refs / f"ref-{time.strftime('%Y%m%d-%H%M%S')}-{stem}.{kind}"
        path.write_bytes(data)
        return self.rel(path)
