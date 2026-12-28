"""The studio's logic: turns requests into background jobs that call Agnes."""

import os
import shutil

from agnes.client import FREE_IMAGE_REFS, MAX_VIDEO_AUDIOS, MAX_VIDEO_IMAGES
from agnes import HOST, Agnes, AgnesError, ConfigError, VideoFailed, data_uri, load_api_key, parse_breakdown

from . import export
from .errors import Cancelled, Invalid, JobError, NotFound
from .jobs import JobManager
from .store import (FRAMING_WORDS, FRAMINGS, MAX_VIDEO_PROMPT, MOVEMENT_WORDS, MOVEMENTS, camera_key, chosen_take,
                    compose_prompt, iter_shots, locate, now, project_stills, reference_note, reference_phrases, shot_number,
                    shot_references, shot_seconds, video_of, video_prompt_for, VIDEO_MODES)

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

            def add(project):
                target = locate(project, sid)[2]
                if target:
                    target["stills"].append({"file": rel, "url": url, "at": now()})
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

    def _frame(self, file, which):
        """A frame's file as a data: URI, refusing one whose file has gone."""
        try:
            return data_uri(self.store.resolve_media(file))
        except (Invalid, OSError):
            raise Invalid(f"The {which} frame's file is gone; pick another still.") from None

    def _local(self, file):
        """A project file as a data: URI. Agnes takes these anywhere it takes a link, and a
        local file can't expire the way Agnes's own links do."""
        try:
            return data_uri(self.store.resolve_media(file))
        except (Invalid, OSError):
            raise Invalid("A picture or sound this video needs is missing. Remove it or choose another one.") from None

    def video_inputs(self, project, scene, shot, mode):
        """(start_video keyword arguments, prompt prefix naming the pictures and sounds, note for the
        job). Raises Invalid with a reason the user can act on when an input is missing."""
        if mode in ("start", "end", "start_end"):
            start, end = self.frame_files(shot, mode)
            if mode != "end" and not start:
                raise Invalid("Make a still or pick a start frame first, then animate it.")
            if mode != "start" and not end:
                raise Invalid("Pick an end frame first, from the shot's Frames list.")
            return {"first_frame": start and self._frame(start, "start"),
                    "last_frame": end and self._frame(end, "end")}, "", ""
        if mode == "reference":
            images, phrases = [], []
            own = self._own_still(shot)
            own = own and self._local(own)
            if own:
                images.append(own)
                phrases.append("<Picture 1> is this shot's own picture")
            photos, left_photos = shot_references(project, scene, limit=MAX_VIDEO_IMAGES - len(images))
            images += [self._local(ref["file"]) for ref in photos]
            phrases += reference_phrases(photos, lambda n: f"<Picture {n}>", len(phrases) + 1)
            sounds, left_sounds = shot_references(project, scene, limit=MAX_VIDEO_AUDIOS, kind="sound")
            audios = [self._local(ref["file"]) for ref in sounds]
            phrases += reference_phrases(sounds, lambda n: f"<Audio {n}>")
            if not images and not audios:
                raise Invalid("Make a still for this shot, or add a reference photo or sound to the project or scene.")
            left = left_photos + left_sounds
            note = f"Agnes takes {MAX_VIDEO_IMAGES} pictures and {MAX_VIDEO_AUDIOS} sounds; {left} were left out." if left else ""
            return {"images": images, "audios": audios}, f"References: {'; '.join(phrases)}. ", note
        return {}, "", ""  # text

    def _set_pending(self, pid, sid, pending):
        def change(project):
            shot = locate(project, sid)[2]
            if shot:
                shot["pending"] = pending

        self.store.mutate(pid, change)

    def _video_job(self, pid, sid, mode):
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
                video_id, kind, seconds = pending["video_id"], pending["mode"], pending["seconds"]
                seed = pending.get("seed")
                kind = "start" if kind == "keyframe" else kind
                frames = (pending.get("start_frame"), pending.get("end_frame"))
            else:
                seconds, seed, kind = shot_seconds(video, shot), shot["seed"], mode
                frames = self.frame_files(shot, mode)
                try:
                    inputs, prefix, note = self.video_inputs(project, scene, shot, mode)
                except Invalid as error:  # something changed since the job was queued
                    raise JobError(str(error)) from None
                if note:
                    job.say(note)
                written, source = video_prompt_for(project, scene, shot, mode)
                if source == "stale":
                    job.say("The written prompt is for another mode, so the built prompt is used. Write prompt again for this mode.")
                prompt = prefix + written
                job.say("Asking Agnes's free video queue for a place")
                video_id = agnes.start_video(prompt, seconds=seconds, ratio=video["ratio"], seed=seed,
                                             wait_minutes=QUEUE_WAIT_MINUTES, **inputs)
                self._set_pending(pid, sid, {"video_id": video_id, "mode": kind, "seconds": seconds, "seed": seed,
                                             "start_frame": frames[0], "end_frame": frames[1], "since": now()})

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

            def add(project):
                target = locate(project, sid)[2]
                if target:
                    target["videos"].append({"file": rel, "at": now(), "mode": kind, "seconds": seconds, "seed": seed,
                                              "start_frame": frames[0], "end_frame": frames[1]})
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
