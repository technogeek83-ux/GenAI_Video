"""Background jobs for the studio.

Two lanes, each with one worker, so work in a lane runs one job at a time:
  light: text, still images and exports (quick)
  video: videos (slow, and the free tier allows very few at once)
"""

import queue
import threading
import time
import uuid

from .errors import Busy, Cancelled, JobError


class Job:
    def __init__(self, kind, lane, project, shot, label, fn):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.lane, self.project, self.shot, self.label, self.fn = kind, lane, project, shot, label, fn
        self.state = "queued"  # queued, running, done, failed, cancelled
        self.message = "Waiting in line"
        self.progress = None
        self.error = None
        self.result = None
        self.created = time.time()
        self.started = None
        self.finished = None
        self.cancel_event = threading.Event()

    @property
    def active(self):
        return self.state in ("queued", "running")

    def say(self, message, progress=None):
        self.message = message
        if progress is not None:
            self.progress = progress

    def check(self):
        if self.cancel_event.is_set():
            raise Cancelled()

    def sleep(self, seconds):
        """Wait, but wake up straight away if the job is cancelled."""
        if self.cancel_event.wait(seconds):
            raise Cancelled()

    def public(self):
        return {
            "id": self.id, "kind": self.kind, "project": self.project, "shot": self.shot,
            "label": self.label, "state": self.state, "message": self.message, "progress": self.progress,
            "error": self.error, "result": self.result, "created": int(self.created),
            "started": int(self.started) if self.started else None,
            "finished": int(self.finished) if self.finished else None,
        }


class JobManager:
    LANES = ("light", "video")
    KEEP = 100  # finished jobs remembered

    def __init__(self):
        self.jobs = []
        self.lock = threading.Lock()
        self.queues = {lane: queue.Queue() for lane in self.LANES}
        self.threads = []

    def start(self):
        for lane in self.LANES:
            thread = threading.Thread(target=self._work, args=(lane,), name=f"jobs-{lane}", daemon=True)
            thread.start()
            self.threads.append(thread)

    def stop(self):
        for lane in self.LANES:
            self.queues[lane].put(None)

    def submit(self, kind, lane, project, shot, label, fn):
        with self.lock:
            if any(j.active and (j.kind, j.project, j.shot) == (kind, project, shot) for j in self.jobs):
                raise Busy("That is already queued or running.")
            job = Job(kind, lane, project, shot, label, fn)
            self.jobs.append(job)
            finished = [j for j in self.jobs if not j.active]
            for old in finished[: max(0, len(finished) - self.KEEP)]:
                self.jobs.remove(old)
        self.queues[lane].put(job)
        return job

    def cancel(self, job_id):
        with self.lock:
            for job in self.jobs:
                if job.id == job_id and job.active:
                    job.cancel_event.set()
                    if job.state == "queued":
                        job.state, job.message, job.finished = "cancelled", "Cancelled", time.time()
                    return True
        return False

    def listing(self):
        with self.lock:
            return [j.public() for j in reversed(self.jobs)]

    def _work(self, lane):
        while True:
            job = self.queues[lane].get()
            if job is None:
                return
            if job.state != "queued":  # cancelled while waiting
                continue
            job.state, job.started, job.message = "running", time.time(), "Starting"
            try:
                job.result = job.fn(job)
                job.state, job.message = "done", "Done"
            except Cancelled:
                job.state, job.message = "cancelled", "Cancelled"
            except JobError as error:
                job.state, job.error, job.message = "failed", str(error), "Failed"
            except Exception as error:  # a bug must not kill the worker
                job.state, job.error, job.message = "failed", f"Unexpected error: {error!r}", "Failed"
            job.finished = time.time()
