"""The studio's logic: turns requests into background jobs that call Agnes."""

import os
import shutil

from agnes.client import MAX_VIDEO_IMAGES
from agnes import HOST, Agnes, AgnesError, ConfigError, VideoFailed, data_uri, load_api_key, parse_shot_reply

from . import export
from .errors import Cancelled, Invalid, JobError, NotFound
from .jobs import JobManager
from .store import compose_prompt, now, reference_note, reference_phrases

QUEUE_WAIT_MINUTES = 60
QUEUE_RETRY_SECONDS = 5  # how often to ask again while the free video queue is full

WRITE_INSTRUCTIONS = """You are a film director and cinematographer writing a shot list.
Turn the idea into exactly {count} shots, in story order.

Rules:
- The first line must start with "OUTFIT:" followed by one exact clothing design: garment,
  colour, fabric, neckline, sleeves, waist, length and details. If the user gives an outfit,
  repeat it unchanged. The same outfit is worn in every shot.
- Then write exactly {count} lines, one per shot. No numbering, headings, blank lines or commentary.
- Each line is one paragraph describing a single still frame of that moment: the action and
  pose, expression, setting, light, camera framing and lens.
- Do NOT describe who the character is or what they wear. The app adds that to every shot.
- The shots should flow as a sequence, with natural variety of framing."""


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

    def shot_of(self, project, sid):
        for shot in project["shots"]:
            if shot["id"] == sid:
                return shot
        return None

    def require_shot(self, pid, sid):
        project = self.store.get(pid)
        if not self.shot_of(project, sid):
            raise NotFound("shot not found")
        return project

    def view(self, project):
        """The project as the browser sees it, with each shot's full prompt added."""
        for shot in project["shots"]:
            shot["full_prompt"] = compose_prompt(project, shot)
        return project

    def status(self):
        try:
            self.key_provider()
            has_key = True
        except ConfigError:
            has_key = False
        return {"has_key": has_key, "ffmpeg": bool(shutil.which("ffmpeg")), "host": self.host,
                "output": str(self.store.output), "queue_wait_minutes": QUEUE_WAIT_MINUTES}

    def test_connection(self):
        try:
            reply = self.client(tries=1).chat("Reply briefly.", "Reply with the single word: OK")
        except (JobError, AgnesError) as error:
            return {"ok": False, "message": str(error)}
        return {"ok": True, "message": f"Connected. The text model replied: {reply.strip()[:40]}"}

    # ---- quick edits ----------------------------------------------------------

    def choose_still(self, pid, sid, index):
        def change(project):
            shot = self.shot_of(project, sid)
            if not shot:
                raise NotFound("shot not found")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(shot["stills"]):
                raise Invalid("no such still")
            shot["chosen"] = index

        return self.view(self.store.mutate(pid, change))

    def remove_media(self, pid, sid, kind, index):
        """Take a still or a video off a shot. The file stays in the library."""
        def change(project):
            shot = self.shot_of(project, sid)
            if not shot:
                raise NotFound("shot not found")
            key = {"still": "stills", "video": "videos"}.get(kind)
            if not key or not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(shot[key]):
                raise Invalid("nothing to remove")
            del shot[key][index]
            if key == "stills":
                if shot["chosen"] == index:
                    shot["chosen"] = len(shot["stills"]) - 1 if shot["stills"] else None
                elif shot["chosen"] is not None and shot["chosen"] > index:
                    shot["chosen"] -= 1

        return self.view(self.store.mutate(pid, change))

    def open_folder(self, pid):
        folder = self.store.folder(pid)
        if hasattr(os, "startfile"):
            os.startfile(folder)  # opens File Explorer
        return str(folder)

    # ---- jobs -----------------------------------------------------------------

    def start_write(self, pid, idea, character, outfit, count):
        self.store.get(pid)
        if not isinstance(idea, str) or not idea.strip():
            raise Invalid("Describe your idea first")
        if not isinstance(count, int) or not 1 <= count <= 12:
            raise Invalid("choose 1 to 12 shots")
        character = character if isinstance(character, str) else ""
        outfit = outfit if isinstance(outfit, str) else ""
        request = (f"Idea: {idea.strip()[:4000]}\nCharacter: {character.strip()[:1500] or 'not specified'}\n"
                   f"Outfit: {outfit.strip()[:1500] or 'choose one'}\nNumber of shots: {count}")

        def run(job):
            job.say("The text model is writing your shots")
            reply = self.client(job).chat(WRITE_INSTRUCTIONS.format(count=count), request)
            written_outfit, shots = parse_shot_reply(reply, count)
            if not shots:
                raise JobError("The text model did not return any shots. Please try again.")
            return {"outfit": written_outfit, "shots": shots}

        return self.jobs.submit("write", "light", pid, None, "Write shots", self._reporting(run))

    def start_still(self, pid, sid):
        project = self.require_shot(pid, sid)
        number = project["shots"].index(self.shot_of(project, sid)) + 1

        def run(job):
            project = self.store.get(pid)
            shot = self.shot_of(project, sid)
            if not shot:
                raise JobError("That shot was removed.")
            prompt = compose_prompt(project, shot)
            if not shot["prompt"].strip():
                raise JobError("Write a prompt for this shot first.")
            references = []
            for ref in project["references"]:
                try:
                    references.append(data_uri(self.store.resolve_media(ref["file"])))
                except Invalid:
                    raise JobError("A reference photo is missing. Remove it or choose another one.") from None
            prompt = reference_note(project["references"], lambda n: f"image {n}") + prompt
            agnes = self.client(job)
            settings = project["settings"]
            job.say("Generating the still")
            url = agnes.image(prompt, model=settings["image_model"], ratio=settings["ratio"], references=references)
            job.check()
            job.say("Saving the image")
            path = agnes.download(url, "image", self.store.folder(pid) / "images", sid)
            rel = self.store.rel(path)

            def add(project):
                target = self.shot_of(project, sid)
                if target:
                    target["stills"].append({"file": rel, "url": url, "at": now()})
                    target["chosen"] = len(target["stills"]) - 1

            self.store.mutate(pid, add)
            return {"file": rel}

        return self.jobs.submit("still", "light", pid, sid, f"Shot {number} · still", self._reporting(run))

    def start_video(self, pid, sid, mode):
        project = self.require_shot(pid, sid)
        shot = self.shot_of(project, sid)
        number = project["shots"].index(shot) + 1
        if mode not in ("text", "keyframe", "reference", "resume"):
            raise Invalid("unknown video mode")
        if mode == "resume" and not shot["pending"]:
            raise Invalid("there is no video waiting on Agnes for this shot")
        if mode != "resume" and shot["pending"]:
            raise Invalid("a video for this shot is already being made. Use Check again.")
        if mode != "resume" and not shot["prompt"].strip():
            raise Invalid("Write a prompt for this shot first.")
        if mode == "keyframe" and not self._chosen_still_url(shot):
            raise Invalid("Make a still first, then animate it.")
        if mode == "reference" and not self.reference_images(project, shot)[0]:
            raise Invalid("Make a still for this shot first, or add a generated still as a reference photo.")
        return self.jobs.submit("video", "video", pid, sid, f"Shot {number} · video",
                                self._reporting(self._video_job(pid, sid, mode)))

    @staticmethod
    def _reporting(run):
        """Turn Agnes's errors into JobErrors, which the job tray shows as they are."""
        def wrapped(job):
            try:
                return run(job)
            except AgnesError as error:
                raise JobError(str(error)) from None
        return wrapped

    def reference_images(self, project, shot):
        """The pictures a "from references" video is made from: (urls, references used, skipped).

        Agnes must be able to open each picture, so only stills it generated can be used: this
        shot's chosen still first (it is not in `used`), then the project's reference photos that
        are generated stills.
        """
        known = {still["file"]: still["url"] for s in project["shots"] for still in s["stills"] if still.get("url")}
        urls, used, skipped = [], [], 0
        chosen = self._chosen_still_url(shot)
        if chosen:
            urls.append(chosen)
        for ref in project["references"]:
            url = known.get(ref["file"])
            if not url:
                skipped += 1
            elif url not in urls and len(urls) < MAX_VIDEO_IMAGES:
                urls.append(url)
                used.append(ref)
        return urls, used, skipped

    @staticmethod
    def _chosen_still_url(shot):
        if shot["chosen"] is None or shot["chosen"] >= len(shot["stills"]):
            return None
        return shot["stills"][shot["chosen"]].get("url")

    def _set_pending(self, pid, sid, pending):
        def change(project):
            shot = self.shot_of(project, sid)
            if shot:
                shot["pending"] = pending

        self.store.mutate(pid, change)

    def _video_job(self, pid, sid, mode):
        def run(job):
            project = self.store.get(pid)
            shot = self.shot_of(project, sid)
            if not shot:
                raise JobError("That shot was removed.")
            agnes = self.client(job)
            if mode == "resume":
                pending = shot["pending"]
                if not pending:
                    raise JobError("Nothing is waiting on Agnes for this shot.")
                video_id, kind, seconds = pending["video_id"], pending["mode"], pending["seconds"]
            else:
                settings = project["settings"]
                first_frame = self._chosen_still_url(shot) if mode == "keyframe" else None
                prompt, images = compose_prompt(project, shot), ()
                if mode == "reference":
                    images, used, skipped = self.reference_images(project, shot)
                    if not images:
                        raise JobError("There is no generated still to use as a reference.")
                    own = len(images) - len(used)  # 1 if this shot has its own still, else 0
                    phrases = ["<Picture 1> is this shot's own picture"] * own
                    phrases += reference_phrases(used, lambda n: f"<Picture {n}>", own + 1)
                    prompt = f"Reference pictures: {'; '.join(phrases)}. {prompt}"
                    if skipped:
                        job.say(f"{skipped} reference photo(s) were not made by Agnes, so it can't see them. Using {len(images)}.")
                job.say("Asking Agnes's free video queue for a place")
                video_id = agnes.start_video(prompt, seconds=settings["seconds"], ratio=settings["ratio"],
                                             first_frame=first_frame, images=images,
                                             wait_minutes=QUEUE_WAIT_MINUTES)
                kind, seconds = mode, settings["seconds"]
                self._set_pending(pid, sid, {"video_id": video_id, "mode": kind, "seconds": seconds, "since": now()})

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
                target = self.shot_of(project, sid)
                if target:
                    target["videos"].append({"file": rel, "at": now(), "mode": kind, "seconds": seconds})
                    target["pending"] = None

            self.store.mutate(pid, add)
            return {"file": rel}

        return run

    def resume_pending(self):
        """After a restart, pick up videos Agnes was still making."""
        resumed = 0
        for summary in self.store.list_projects():
            project = self.store.get(summary["id"])
            for shot in project["shots"]:
                if shot["pending"]:
                    try:
                        self.start_video(summary["id"], shot["id"], "resume")
                        resumed += 1
                    except Exception:
                        pass
        return resumed

    def start_export(self, pid):
        project = self.store.get(pid)
        clips = [self.store.resolve_media(shot["videos"][-1]["file"]) for shot in project["shots"] if shot["videos"]]
        if not clips:
            raise Invalid("Make at least one video first.")
        export.check_available()

        def run(job):
            return {"file": self.store.rel(export.join_clips(job, clips, self.store.folder(pid) / "export"))}

        return self.jobs.submit("export", "light", pid, None, "Export movie", run)
