"""The studio's logic: turns requests into background jobs that call Agnes."""

import json
import os
import secrets
import shutil

from agnes.client import FREE_IMAGE_REFS, MAX_SEED, MAX_VIDEO_AUDIOS, MAX_VIDEO_IMAGES
from agnes import HOST, VIDEO_MODEL, Agnes, AgnesError, ConfigError, VideoFailed, data_uri, load_api_key, parse_breakdown

from . import export
from .errors import Cancelled, Invalid, JobError, NotFound
from .jobs import JobManager
from .store import (FRAMING_WORDS, FRAMINGS, MAX_VIDEO_PROMPT, MOVEMENT_WORDS, MOVEMENTS, camera_key, chosen_take,
                    chosen_still, compose_prompt, iter_shots, shot_stage, reference_kind, MAX_REFERENCES, _sentence, locate, now, project_stills, reference_note, reference_phrases, shot_number,
                    shot_references, shot_seconds, video_of, video_prompt_for, VIDEO_MODES)

RECIPE_KEYS = ("provider", "model", "mode", "prompt", "seconds", "ratio", "seed", "files", "fingerprints")
QUEUE_WAIT_MINUTES = 60
QUEUE_RETRY_SECONDS = 5  # how often to ask again while the free video queue is full
MAX_WRITE_SCENES, MAX_WRITE_SHOTS = 8, 8  # per request: scenes, and shots per scene

FRAMING_NAMES = ", ".join(label.lower() for key, (label, _) in FRAMINGS.items() if key)
MOVEMENT_NAMES = ", ".join(label.lower() for key, (label, _) in MOVEMENTS.items() if key)

WRITE_INSTRUCTIONS = f"""You are a film director and cinematographer breaking a short film into scenes and shots.

Write exactly {{scenes}} scene(s) with exactly {{shots}} shot(s) each, in story order.

Format, one item per line, nothing else (no numbering, headings, blank lines or commentary):
OUTFIT: one exact clothing design: garment, colour, fabric, neckline, sleeves, waist, length and details
SCENE: short heading | the setting: place, time of day, weather and quality of light
framing | camera movement | the moment
(more shot lines, then the next SCENE line)

Rules:
- If the user gives an outfit, repeat it unchanged. The same outfit is worn in every shot.
- framing is one of: {FRAMING_NAMES}.
- camera movement is one of: {MOVEMENT_NAMES}.
- "the moment" is one paragraph describing a single frame: action and pose, expression,
  what is around them, light and lens. It must also read well as the start of a short video clip.
- Do NOT describe who the character is or what they wear. The app adds that to every shot.
- Do NOT repeat the setting in every shot; the scene line carries it.
- Vary the framing like an editor would: open a scene wide, then move closer for emotion,
  and cut to details. Keep the movement motivated and gentle; AI video favours slow moves."""


# How each video mode reaches Agnes, for the prompt writer.
MODE_BRIEFS = {
    "start": "keyframe: the start frame is a picture the video begins on. It already shows the subject, place and look.",
    "end": "keyframe: the end frame is a picture the video must finish on.",
    "start_end": "keyframe: the video begins on the start frame and finishes on the end frame.",
    "reference": "reference: the pictures and sounds listed under References are given to the model.",
    "text": "text: no pictures or sounds, only this prompt.",
}

PROMPT_INSTRUCTIONS = f"""You write one prompt for Agnes's video model (agnes-video-2.5-flash) for one shot.
Brief it like a camera crew that has never seen the storyboard: one shot, concrete details.

Reply with the prompt only: labelled lines exactly as below, no title, no commentary, no code fences.
Leave out any line that has nothing to say. At most {MAX_VIDEO_PROMPT} characters.

For text and reference modes:
Format: <seconds> s, <ratio>, one continuous shot, no cuts.
Camera: Start <framing and position>. <One main move>, ending on <final view>.
Subject: <who or what; name each reference picture's job, e.g. "face from <Picture 2>">
Action: <one or two concrete beats in order, each with an end point>
Scene: <the place and the 2 or 3 details that carry the shot>
Look: <light source and colour, lens and depth of field, 3 to 5 colours, film style>
Sound: <only if sounds are listed: "<Audio 1> as ...". Then "No dialogue. No music." unless asked>
Keep clean: <what the frame stays free of, e.g. no on-screen text>

For keyframe modes (start, end, start_end), the frames set the look, so write only:
Format: <seconds> s, one continuous shot, no cuts.
Camera: <one main move joining the frames, with a start and an end>
Action: <what moves, and how it ends>
Keep clean: <...>

Rules:
- One main camera move per shot, tied to the subject, in real camera words (push in, pull out,
  pan, tilt, tracking, orbit, crane, handheld, locked-off). Use the shot's camera move if given.
- Motion must be concrete ("takes three steps and stops at the window", not "moves") and must end.
  The clip is short: no more than fits in the given seconds.
- Use the tags exactly as listed, <Picture N> and <Audio N>. Never invent a tag or use @Image.
- Keyframe modes: do not redescribe the frames; describe motion and camera only. Never write a
  Sound line: in keyframe mode the clip has no sound.
- With no sounds listed, write no Sound line: the clip will be silent anyway.
- Keep the character's look and outfit exactly as given; repeat the outfit's key words.
- Phrase exclusions as what should be there ("a quiet empty street"), not a list of "no"s."""


def write_recipe(media_path, record):
    """Save a result's recipe next to it (clip.mp4 -> clip.json), so a file copied out of the
    project still says how it was made. Best effort: the project keeps the same record."""
    try:
        media_path.with_suffix(".json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


class Studio:
    def __init__(self, store, key_provider=load_api_key, host=HOST, timing=None):
        """timing: extra Agnes(...) options such as retry_wait or poll_every (tests make them tiny)."""
        self.store = store
        self.key_provider = key_provider
        self.host = host
        self.timing = timing or {}
        self.jobs = JobManager()

    def start(self):
        self.jobs.start()

    def stop(self):
        self.jobs.stop()

    # ---- helpers --------------------------------------------------------------

    def client(self, job=None, tries=3):
        """An Agnes client. Inside a job its waits can be cancelled and its progress is shown."""
        try:
            key = self.key_provider()
        except ConfigError as error:
            raise JobError(f"{error}") from None
        options = {"tries": tries, "queue_wait": QUEUE_RETRY_SECONDS, **self.timing}
        if job:
            options.update(sleep=job.sleep, notify=job.say)
        return Agnes(key, self.host, **options)

    def require_shot(self, pid, sid):
        """(project, video, scene, shot), or NotFound."""
        project = self.store.get(pid)
        video, scene, shot = locate(project, sid)
        if not shot:
            raise NotFound("shot not found")
        return project, video, scene, shot

    def require_video(self, pid, vid):
        project = self.store.get(pid)
        video = video_of(project, vid)
        if not video:
            raise NotFound("video not found")
        return project, video

    def view(self, project):
        """The project as the browser sees it, with each shot's full prompts added."""
        for _, scene, shot in iter_shots(project):
            shot["full_prompt"] = compose_prompt(project, scene, shot)
            mode = "start" if shot["mode"] == "keyframe" else shot["mode"]
            shot["motion_prompt"], shot["prompt_source"] = video_prompt_for(project, scene, shot, mode)
            shot["stage"] = shot_stage(shot)
        return project

    def status(self):
        try:
            self.key_provider()
            has_key = True
        except ConfigError:
            has_key = False
        return {"has_key": has_key, "ffmpeg": bool(shutil.which("ffmpeg")), "host": self.host,
                "output": str(self.store.output), "queue_wait_minutes": QUEUE_WAIT_MINUTES,
                "framings": [[key, label] for key, (label, _) in FRAMINGS.items()],
                "movements": [[key, label] for key, (label, _) in MOVEMENTS.items()]}

    def test_connection(self):
        try:
            reply = self.client(tries=1).chat("Reply briefly.", "Reply with the single word: OK")
        except (JobError, AgnesError) as error:
            return {"ok": False, "message": str(error)}
        return {"ok": True, "message": f"Connected. The text model replied: {reply.strip()[:40]}"}

    # ---- quick edits ----------------------------------------------------------

    def choose(self, pid, sid, kind, index=None, file=None):
        """Pick the shot's own still ("still"), the take that goes into the cut ("video"), or the
        start or end frame of its videos ("start_frame", "end_frame"): any still in the project,
        by file; file None clears it."""
        def change(project):
            shot = locate(project, sid)[2]
            if not shot:
                raise NotFound("shot not found")
            if kind in ("start_frame", "end_frame"):
                if file is not None and not (isinstance(file, str) and file in project_stills(project)):
                    raise Invalid("That still is not in this project")
                shot[kind] = file
                return
            key, field = {"still": ("stills", "chosen"), "video": ("videos", "take")}.get(kind, (None, None))
            if not key or not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(shot[key]):
                raise Invalid("no such version")
            shot[field] = index

        return self.view(self.store.mutate(pid, change))

    def approve(self, pid, sid, what, value=True):
        """Approve (or un-approve) the shot's chosen still or the take in its cut."""
        def change(project):
            shot = locate(project, sid)[2]
            if not shot:
                raise NotFound("shot not found")
            if what == "still":
                file = chosen_still(shot)
            elif what == "take":
                take = chosen_take(shot)
                file = take and take["file"]
            else:
                raise Invalid("approve a still or a take")
            if value and not file:
                raise Invalid(f"there is no {what} to approve yet")
            shot[f"approved_{what}"] = file if value else None

        return self.view(self.store.mutate(pid, change))

    def remove_media(self, pid, sid, kind, index):
        """Take a still or a video off a shot. The file stays in the library."""
        def change(project):
            shot = locate(project, sid)[2]
            if not shot:
                raise NotFound("shot not found")
            key, field = {"still": ("stills", "chosen"), "video": ("videos", "take")}.get(kind, (None, None))
            if not key or not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(shot[key]):
                raise Invalid("nothing to remove")
            del shot[key][index]
            picked = shot[field]
            if picked == index:  # a still is always chosen; a take falls back to "the newest"
                shot[field] = (len(shot[key]) - 1 if shot[key] else None) if key == "stills" else None
            elif picked is not None and picked > index:
                shot[field] = picked - 1

        return self.view(self.store.mutate(pid, change))

    def open_folder(self, pid):
        folder = self.store.folder(pid)
        if hasattr(os, "startfile"):
            os.startfile(folder)  # opens File Explorer
        return str(folder)

    # ---- jobs -----------------------------------------------------------------

    def start_write(self, pid, vid, cid, idea, scenes, shots):
        """Write a breakdown for a video (scenes and shots) or, with cid, the shots of one scene.

        The job puts the result into the project itself, once, and bumps its revision: every
        open window then reloads, and one still holding the old shots can't save over them.
        """
        project, video = self.require_video(pid, vid)
        scene = next((c for c in video["scenes"] if c["id"] == cid), None) if cid else None
        if cid and not scene:
            raise NotFound("scene not found")
        if not isinstance(idea, str) or not idea.strip():
            raise Invalid("Describe the idea for this video first")
        for value, limit, what in ((scenes, MAX_WRITE_SCENES, "scenes"), (shots, MAX_WRITE_SHOTS, "shots per scene")):
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= limit:
                raise Invalid(f"choose 1 to {limit} {what}")
        story = project["story"]
        lines = [f"Idea: {idea.strip()[:4000]}",
                 f"Character: {story['character'][:1500] or 'not specified'}",
                 f"Outfit: {(scene and scene['outfit'] or story['outfit'])[:1500] or 'choose one'}",
                 f"Look: {story['style'][:500] or 'cinematic'}"]
        if scene:
            scenes = 1
            lines.append(f"Write only this scene: {scene['heading'] or 'untitled'}"
                         + (f" | {scene['setting']}" if scene["setting"] else ""))
        lines.append(f"Scenes: {scenes}. Shots per scene: {shots}.")
        request = "\n".join(lines)
        label = f"{video['title']} · " + (f"write scene {video['scenes'].index(scene) + 1}" if scene else "write scenes")

        def run(job):
            job.say("The text model is breaking the idea into scenes and shots")
            reply = self.client(job).chat(WRITE_INSTRUCTIONS.format(scenes=scenes, shots=shots), request)
            outfit, written = parse_breakdown(reply)
            if not written:
                raise JobError("The text model did not return any shots. Please try again.")
            result = []
            for part in written[:scenes]:
                result.append({"heading": part["heading"][:200], "setting": part["setting"][:1500],
                               "shots": [self._shot_from_writer(s) for s in part["shots"][:shots]]})
            job.check()
            try:
                made = self.store.apply_breakdown(pid, vid, cid, outfit[:1500], result)
            except NotFound as error:
                raise JobError(f"{error} The shots were not added.") from None
            return {"video": vid, "scene": cid, "scenes": len(result), "shots": made}

        return self.jobs.submit("write", "light", pid, cid or vid, label, self._reporting(run))

    @staticmethod
    def _shot_from_writer(shot):
        """Map the writer's camera words to the studio's; words that match nothing stay in the prompt."""
        framing = camera_key(shot["framing"], FRAMING_WORDS)
        movement = camera_key(shot["movement"], MOVEMENT_WORDS)
        prompt = shot["prompt"]
        leftovers = [words for words, key in ((shot["framing"], framing), (shot["movement"], movement)) if words and not key]
        if leftovers:
            prompt = ". ".join(leftovers + [prompt])
        return {"prompt": prompt[:4000], "framing": framing, "movement": movement}

    def start_prompt(self, pid, sid, mode):
        """Have the text model write the shot's video prompt for this mode, following the
        video prompt guide (docs/video-prompt-guide.md). The result goes into the shot, where
        the user can edit it; Make video uses it while the shot stays in that mode."""
        project, video, scene, shot = self.require_shot(pid, sid)
        mode = "start" if mode == "keyframe" else mode
        if mode not in VIDEO_MODES:
            raise Invalid("unknown video mode")
        if not shot["prompt"].strip():
            raise Invalid("Describe this moment first, then write the video prompt.")
        _, prefix, _ = self.video_inputs(project, scene, shot, mode)  # refuses a mode that can't run yet
        story = project["story"]
        framing = FRAMINGS.get(shot["framing"], FRAMINGS[""])[1]
        movement = MOVEMENTS.get(shot["movement"], MOVEMENTS[""])[1]
        lines = [f"Mode: {MODE_BRIEFS[mode]}",
                 f"Seconds: {shot_seconds(video, shot)}. Ratio: {video['ratio']}.",
                 f"Character: {story['character'][:1500] or 'not specified'}",
                 f"Outfit: {(scene['outfit'] or story['outfit'])[:1500] or 'not specified'}",
                 f"Look: {story['style'][:500] or 'cinematic'}",
                 f"Scene: {scene['heading'] or 'untitled'}" + (f" | {scene['setting'][:1500]}" if scene["setting"] else ""),
                 f"The moment: {shot['prompt'][:4000]}",
                 f"Framing: {framing or 'your choice'}. Camera move: {movement or 'your choice'}."]
        if prefix:
            lines.append(prefix.strip())
        if mode in ("start", "start_end"):
            lines.append("Start frame: given (a still of this moment).")
        if mode in ("end", "start_end"):
            lines.append("End frame: given.")
        request = "\n".join(lines)
        label = f"{video['title']} · shot {shot_number(video, sid)} · write prompt"

        def run(job):
            job.say("The text model is writing the video prompt")
            reply = self.client(job).chat(PROMPT_INSTRUCTIONS, request, max_tokens=1500)
            written = reply.strip().strip("`").strip()
            if not written:
                raise JobError("The text model did not return a prompt. Please try again.")
            job.check()

            def put(project):
                target = locate(project, sid)[2]
                if not target:
                    raise JobError("That shot was removed.")
                target["video_prompt"] = written[:MAX_VIDEO_PROMPT]
                target["video_prompt_mode"] = mode

            self.store.mutate(pid, put)
            return {"mode": mode, "length": len(written)}

        return self.jobs.submit("prompt", "light", pid, sid, label, self._reporting(run))

    def start_chain(self, pid, sid):
        """Start the next shot where this one ends: its take's last frame becomes a still of the
        next shot and that shot's start frame."""
        project, video, _, shot = self.require_shot(pid, sid)
        take = chosen_take(shot)
        if not take:
            raise Invalid("Make a take of this shot first; its last frame starts the next shot.")
        order = [s for c in video["scenes"] for s in c["shots"]]
        index = next(i for i, s in enumerate(order) if s["id"] == sid)
        if index + 1 >= len(order):
            raise Invalid("This is the last shot of the cut, so there is no next shot to chain into.")
        nxt = order[index + 1]["id"]
        clip = self.store.resolve_media(take["file"])
        export.check_available()
        label = f"{video['title']} · shot {shot_number(video, sid)} → {shot_number(video, nxt)} · chain"

        def run(job):
            job.say("Taking the last frame of the take")
            path = export.last_frame(clip, self.store.folder(pid) / "images", f"{nxt}_from_{sid}")
            rel = self.store.rel(path)
            still = {"file": rel, "at": now(), "from_take": take["file"]}
            write_recipe(path, still)

            def add(project):
                target = locate(project, nxt)[2]
                if not target:
                    raise JobError("The next shot was removed.")
                target["stills"].append(still)
                if target["chosen"] is None:
                    target["chosen"] = len(target["stills"]) - 1
                target["start_frame"] = rel
                target["mode"] = "start"
                project["rev"] += 1  # the mode is text the browser saves: open windows reload instead of saving over it

            self.store.mutate(pid, add)
            return {"file": rel, "shot": nxt}

        return self.jobs.submit("chain", "light", pid, sid, label, run)

    def start_sheet(self, pid):
        """Make a character sheet (front, three-quarter, profile, full body in the outfit) from the
        bible and the cast photos, and add it to the cast references as the "sheet"."""
        project = self.store.get(pid)
        story = project["story"]
        if not story["character"].strip():
            raise Invalid("Describe the character in the bible first.")
        photos = [r for r in project["references"] if reference_kind(r["file"]) == "photo"]
        if len(photos) >= MAX_REFERENCES and not any(r["role"] == "sheet" for r in photos):
            raise Invalid(f"The cast already has {MAX_REFERENCES} photos. Remove one to make room for the sheet.")
        refs = [r for r in photos if r["role"] != "sheet"][:FREE_IMAGE_REFS]
        prompt = (reference_note(refs, lambda n: f"image {n}")
                  + "Character reference sheet on a plain light grey background, even soft studio light, no text or labels. "
                  + "The same person four times, side by side: front view, three-quarter view, side profile, and full body "
                  + f"showing the complete outfit. Character: {_sentence(story['character'])}. "
                  + (f"Outfit, exactly this design: {_sentence(story['outfit'])}. " if story["outfit"].strip() else "")
                  + f"Look: {_sentence(story['style']) or 'photorealistic'}.")

        def run(job):
            references = [self._local(r["file"]) for r in refs]
            agnes = self.client(job)
            job.say("Generating the character sheet")
            url = agnes.image(prompt, model=project["settings"]["image_model"], ratio="16:9", references=references)
            job.check()
            path = agnes.download(url, "image", self.store.refs, f"sheet-{pid}")
            rel = self.store.rel(path)
            write_recipe(path, {"file": rel, "url": url, "at": now(), "provider": "agnes", "model": project["settings"]["image_model"],
                                "prompt": prompt, "ratio": "16:9", "references": [r["file"] for r in refs]})

            def add(project):
                kept = [r for r in project["references"] if r["role"] != "sheet"]
                project["references"] = [{"file": rel, "role": "sheet"}] + kept  # first, so stills and videos use it first
                project["rev"] += 1  # open windows reload, so none saves the old cast list over it

            self.store.mutate(pid, add)
            return {"file": rel}

        return self.jobs.submit("sheet", "light", pid, None, "Character sheet", self._reporting(run))

    def _local(self, file):
        return self.encode({"f": file})["f"]

    def start_still(self, pid, sid):
        project, video, _, _ = self.require_shot(pid, sid)
        label = f"{video['title']} · shot {shot_number(video, sid)} · still"

        def run(job):
            project = self.store.get(pid)
            video, scene, shot = locate(project, sid)
            if not shot:
                raise JobError("That shot was removed.")
            if not shot["prompt"].strip():
                raise JobError("Write a prompt for this shot first.")
            refs, left_out = shot_references(project, scene, limit=FREE_IMAGE_REFS)
            references = []
            for ref in refs:
                try:
                    references.append(data_uri(self.store.resolve_media(ref["file"])))
                except Invalid:
                    raise JobError("A reference photo is missing. Remove it or choose another one.") from None
            if left_out:
                job.say(f"A still uses up to {FREE_IMAGE_REFS} reference photos for free; "
                        f"{left_out} were left out (the cast comes first, then this scene's places).")
            prompt = reference_note(refs, lambda n: f"image {n}") + compose_prompt(project, scene, shot)
            agnes = self.client(job)
            job.say("Generating the still")
            url = agnes.image(prompt, model=project["settings"]["image_model"], ratio=video["ratio"], references=references)
            job.check()
            job.say("Saving the image")
            path = agnes.download(url, "image", self.store.folder(pid) / "images", sid)
            rel = self.store.rel(path)
            still = {"file": rel, "url": url, "at": now(), "provider": "agnes", "model": project["settings"]["image_model"],
                     "prompt": prompt, "ratio": video["ratio"], "references": [ref["file"] for ref in refs]}
            write_recipe(path, still)

            def add(project):
                target = locate(project, sid)[2]
                if target:
                    target["stills"].append(still)
                    target["chosen"] = len(target["stills"]) - 1

            self.store.mutate(pid, add)
            return {"file": rel}

        return self.jobs.submit("still", "light", pid, sid, label, self._reporting(run))

    def start_video(self, pid, sid, mode):
        project, video, scene, shot = self.require_shot(pid, sid)
        mode = "start" if mode == "keyframe" else mode  # older pages and saved takes
        if mode not in VIDEO_MODES + ("resume",):
            raise Invalid("unknown video mode")
        if mode == "resume" and not shot["pending"]:
            raise Invalid("there is no video waiting on Agnes for this shot")
        if mode != "resume" and shot["pending"]:
            raise Invalid("a video for this shot is already being made. Use Check again.")
        if mode != "resume" and not shot["prompt"].strip():
            raise Invalid("Write a prompt for this shot first.")
        if mode != "resume":
            self.video_inputs(project, scene, shot, mode)  # refuses now, before queuing, if something is missing
        label = f"{video['title']} · shot {shot_number(video, sid)} · video"
        return self.jobs.submit("video", "video", pid, sid, label, self._reporting(self._video_job(pid, sid, mode)))

    @staticmethod
    def _reporting(run):
        """Turn Agnes's errors into JobErrors, which the job tray shows as they are."""
        def wrapped(job):
            try:
                return run(job)
            except AgnesError as error:
                raise JobError(str(error)) from None
        return wrapped

    @staticmethod
    def _own_still(shot):
        """The file of the shot's own chosen still, or None."""
        index = shot["chosen"]
        return shot["stills"][index]["file"] if index is not None and 0 <= index < len(shot["stills"]) else None

    def frame_files(self, shot, mode):
        """(start file, end file) a video in this mode would use: the start frame, or else the
        shot's own still; the end frame. None where the mode uses no such frame."""
        start = (shot["start_frame"] or self._own_still(shot)) if mode in ("start", "start_end") else None
        end = shot["end_frame"] if mode in ("end", "start_end") else None
        return start, end

    def _check_file(self, file, message):
        """The file's path, refusing one that has gone."""
        try:
            return self.store.resolve_media(file)
        except (Invalid, OSError):
            raise Invalid(message) from None

    def video_inputs(self, project, scene, shot, mode):
        """(files, prompt prefix naming the pictures and sounds, note for the job). files is
        {"first_frame": file, "last_frame": file} or {"images": [files], "audios": [files]}:
        project files, checked to exist; encode() turns them into what Agnes takes. Raises
        Invalid with a reason the user can act on when an input is missing."""
        if mode in ("start", "end", "start_end"):
            start, end = self.frame_files(shot, mode)
            if mode != "end" and not start:
                raise Invalid("Make a still or pick a start frame first, then animate it.")
            if mode != "start" and not end:
                raise Invalid("Pick an end frame first, from the shot's Frames list.")
            files = {}
            for key, file, which in (("first_frame", start, "start"), ("last_frame", end, "end")):
                if file:
                    self._check_file(file, f"The {which} frame's file is gone; pick another still.")
                    files[key] = file
            return files, "", ""
        if mode == "reference":
            missing = "A picture or sound this video needs is missing. Remove it or choose another one."
            images, phrases = [], []
            own = self._own_still(shot)
            if own:
                self._check_file(own, missing)
                images.append(own)
                phrases.append("<Picture 1> is this shot's own picture")
            photos, left_photos = shot_references(project, scene, limit=MAX_VIDEO_IMAGES - len(images))
            images += [ref["file"] for ref in photos]
            phrases += reference_phrases(photos, lambda n: f"<Picture {n}>", len(phrases) + 1)
            sounds, left_sounds = shot_references(project, scene, limit=MAX_VIDEO_AUDIOS, kind="sound")
            audios = [ref["file"] for ref in sounds]
            phrases += reference_phrases(sounds, lambda n: f"<Audio {n}>")
            for file in images + audios:
                self._check_file(file, missing)
            if not images and not audios:
                raise Invalid("Make a still for this shot, or add a reference photo or sound to the project or scene.")
            left = left_photos + left_sounds
            note = f"Agnes takes {MAX_VIDEO_IMAGES} pictures and {MAX_VIDEO_AUDIOS} sounds; {left} were left out." if left else ""
            return {"images": images, "audios": audios}, f"References: {'; '.join(phrases)}. ", note
        return {}, "", ""  # text

    def encode(self, files):
        """video_inputs' files as start_video keyword arguments: data: URIs, which Agnes takes
        anywhere it takes a link, and which can't expire the way Agnes's own links do."""
        def uri(file):
            try:
                return data_uri(self.store.resolve_media(file))
            except (Invalid, OSError):
                raise Invalid("A picture or sound this video needs is missing. Remove it or choose another one.") from None
        return {key: [uri(f) for f in value] if isinstance(value, list) else uri(value) for key, value in files.items()}

    def fingerprint(self, file):
        """The first 16 hex digits of a file's SHA-256, so a recipe can tell if a file changed."""
        import hashlib
        try:
            return hashlib.sha256(self.store.resolve_media(file).read_bytes()).hexdigest()[:16]
        except (Invalid, OSError):
            return None

    def _set_pending(self, pid, sid, pending):
        def change(project):
            shot = locate(project, sid)[2]
            if shot:
                shot["pending"] = pending

        self.store.mutate(pid, change)

    def _recipe(self, project, scene, shot, video, mode, job=None):
        """Everything one video sends, so a take can be remade exactly: provider, model, mode,
        the prompt as sent, seconds, ratio, seed, and each picture and sound with a fingerprint."""
        try:
            files, prefix, note = self.video_inputs(project, scene, shot, mode)
        except Invalid as error:  # something changed since the job was queued
            raise JobError(str(error)) from None
        if note and job:
            job.say(note)
        written, source = video_prompt_for(project, scene, shot, mode)
        if source == "stale" and job:
            job.say("The written prompt is for another mode, so the built prompt is used. Write prompt again for this mode.")
        used = [f for value in files.values() for f in (value if isinstance(value, list) else [value])]
        return {"provider": "agnes", "model": VIDEO_MODEL, "mode": mode, "prompt": prefix + written,
                "seconds": shot_seconds(video, shot), "ratio": video["ratio"], "seed": shot["seed"],
                "files": files, "fingerprints": {f: self.fingerprint(f) for f in used}}

    def start_remake(self, pid, sid, index, new_seed=False):
        """Make a take again from its recipe: exactly (same prompt, inputs and seed), or with a new seed."""
        project, video, scene, shot = self.require_shot(pid, sid)
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(shot["videos"]):
            raise Invalid("no such take")
        if shot["pending"]:
            raise Invalid("a video for this shot is already being made. Use Check again.")
        take = shot["videos"][index]
        if not take.get("prompt"):
            raise Invalid("This take was made before Studio kept recipes, so it can't be remade exactly.")
        recipe = {key: take.get(key) for key in RECIPE_KEYS}
        recipe["files"] = recipe["files"] or {}
        for value in recipe["files"].values():
            for file in value if isinstance(value, list) else [value]:
                self._check_file(file, "A picture or sound this take used is gone, so it can't be remade exactly.")
        if new_seed:
            recipe["seed"] = secrets.randbelow(MAX_SEED + 1)
        label = f"{video['title']} · shot {shot_number(video, sid)} · remake take {index + 1}"
        return self.jobs.submit("video", "video", pid, sid, label, self._reporting(self._video_job(pid, sid, recipe["mode"], recipe)))

    def _video_job(self, pid, sid, mode, recipe=None):
        """recipe: remake a take from its recipe instead of building one from the shot now."""
        def run(job):
            project = self.store.get(pid)
            video, scene, shot = locate(project, sid)
            if not shot:
                raise JobError("That shot was removed.")
            agnes = self.client(job)
            if mode == "resume":
                pending = shot["pending"]
                if not pending:
                    raise JobError("Nothing is waiting on Agnes for this shot.")
                video_id = pending["video_id"]
                kind = "start" if pending["mode"] == "keyframe" else pending["mode"]
                made = dict(pending.get("recipe") or {"mode": kind, "seconds": pending["seconds"], "seed": pending.get("seed")})
                frames = (pending.get("start_frame"), pending.get("end_frame"))
            else:
                made = dict(recipe) if recipe else self._recipe(project, scene, shot, video, mode, job)
                if recipe:
                    changed = [f for f, mark in (recipe.get("fingerprints") or {}).items() if mark and self.fingerprint(f) != mark]
                    if changed:
                        job.say(f"{len(changed)} of the pictures or sounds changed since this take was made; the new versions are sent.")
                kind, files = made["mode"], made["files"]
                frames = (files.get("first_frame"), files.get("last_frame"))
                try:
                    inputs = self.encode(files)
                except Invalid as error:
                    raise JobError(str(error)) from None
                job.say("Asking Agnes's free video queue for a place")
                video_id = agnes.start_video(made["prompt"], seconds=made["seconds"], ratio=made["ratio"], seed=made["seed"],
                                             wait_minutes=QUEUE_WAIT_MINUTES, **inputs)
                self._set_pending(pid, sid, {"video_id": video_id, "mode": kind, "seconds": made["seconds"], "seed": made["seed"],
                                             "start_frame": frames[0], "end_frame": frames[1], "since": now(), "recipe": made})

            def on_status(status, progress, elapsed):  # the browser counts the time itself
                job.say(f"Agnes is making the video: {status}" + (f" {progress}%" if progress is not None else ""), progress)

            job.say("Accepted by Agnes. This usually takes 6 to 10 minutes.")
            try:
                url = agnes.await_video(video_id, on_status=on_status)
            except Cancelled:
                self._set_pending(pid, sid, None)
                raise
            except VideoFailed as error:
                self._set_pending(pid, sid, None)
                raise JobError(str(error)) from None
            except AgnesError as error:  # timeout: Agnes may still finish, keep the ticket
                raise JobError(f"{error}. Use Check again later.") from None

            job.say("Saving the video")
            try:
                path = agnes.download(url, "video", self.store.folder(pid) / "videos", f"{sid}_{kind}")
            except AgnesError as error:
                raise JobError(f"{error}. Use Check again to retry.") from None
            rel = self.store.rel(path)
            take = {"file": rel, "at": now(), "start_frame": frames[0], "end_frame": frames[1], **made, "mode": kind}
            write_recipe(path, take)

            def add(project):
                target = locate(project, sid)[2]
                if target:
                    target["videos"].append(take)
                    target["pending"] = None

            self.store.mutate(pid, add)
            return {"file": rel}

        return run

    def resume_pending(self):
        """After a restart, pick up videos Agnes was still making."""
        resumed = 0
        for summary in self.store.list_projects():
            project = self.store.get(summary["id"])
            for _, _, shot in iter_shots(project):
                if shot["pending"]:
                    try:
                        self.start_video(summary["id"], shot["id"], "resume")
                        resumed += 1
                    except Exception:
                        pass
        return resumed

    def start_animatic(self, pid, vid):
        """A rough cut of a video from what exists now, in seconds and with no video tries: each
        shot's take, else its still held for its length, else a slate; the music underneath."""
        project, video = self.require_video(pid, vid)
        segments = []
        for scene in video["scenes"]:
            for shot in scene["shots"]:
                take, still, seconds = chosen_take(shot), chosen_still(shot), shot_seconds(video, shot)
                if take:
                    segments.append(("take", self.store.resolve_media(take["file"]), seconds))
                elif still:
                    segments.append(("still", self.store.resolve_media(still), seconds))
                else:
                    segments.append(("slate", None, seconds))
        if not segments:
            raise Invalid("Add a shot to this video first.")
        music = video.get("music") and self._check_file(video["music"], "The music file is gone; choose another one.")
        export.check_available()
        stem = self.store.slugify(video["title"])

        def run(job):
            path = export.build_animatic(job, segments, video["ratio"], music, self.store.folder(pid) / "export", stem)
            return {"file": self.store.rel(path), "shots": len(segments)}

        return self.jobs.submit("animatic", "light", pid, vid, f"{video['title']} · rough cut", run)

    def start_export(self, pid, vid):
        """Join the chosen take of every shot of a video, in scene order, into one movie."""
        project, video = self.require_video(pid, vid)
        takes = [chosen_take(shot) for scene in video["scenes"] for shot in scene["shots"]]
        clips = [self.store.resolve_media(take["file"]) for take in takes if take]
        if not clips:
            raise Invalid("Make at least one video for this cut first.")
        export.check_available()
        stem = self.store.slugify(video["title"])

        def run(job):
            return {"file": self.store.rel(export.join_clips(job, clips, self.store.folder(pid) / "export", stem))}

        return self.jobs.submit("export", "light", pid, vid, f"{video['title']} · export", run)
