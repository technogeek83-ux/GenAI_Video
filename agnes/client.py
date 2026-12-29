"""The one place that talks to Agnes.

    agnes = Agnes(key)
    reply = agnes.chat("You are a poet.", "Write a line about rain.")
    url = agnes.image("a red kite over a beach", ratio="3:4")
    video_id = agnes.start_video("waves at dusk", seconds=5, ratio="16:9")
    link = agnes.await_video(video_id)
    path = agnes.download(link, "video", folder, "waves")

Every failure is an AgnesError whose message can be shown to the user as it is. Waiting
(`sleep`), time (`clock`) and progress messages (`notify`) are injected: a studio job passes
its own cancellable sleep, and tests pass fakes, so nothing needs patching.
"""

import base64
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import HOST, IMAGE_MODEL, MODEL, VIDEO_MODEL
from .errors import AgnesError, VideoFailed

# Temporary problems worth retrying: too many requests, queue full, gateway trouble.
RETRY_CODES = {429, 502, 503, 504}
# Dropped connections, timeouts and half-received replies. HTTPError is also an OSError,
# so it is always caught first.
NETWORK_ERRORS = (OSError, http.client.HTTPException)

MAX_VIDEO_IMAGES = 5  # Agnes refuses more reference images than this for a video
MAX_VIDEO_AUDIOS = 3  # and more reference audio clips than this
FREE_IMAGE_REFS = 3  # a still's 4th and later reference images cost money, so they are never sent
MAX_SEED = 2**31 - 1  # the largest seed Agnes takes
MAX_POLL_ERRORS = 10  # consecutive failed status checks before giving up
USER_AGENT = "agnes-tools/1.0"


AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}


def data_uri(path):
    """A picture (PNG, JPG) or sound (MP3, WAV, M4A) as a data: URI. Agnes takes these anywhere
    it takes a link (tested live on 24 Dec 2026: first frame, reference images and audio)."""
    suffix = path.suffix.lower()
    if suffix not in IMAGE_SUFFIXES and suffix not in AUDIO_TYPES:
        raise AgnesError(f"{path.name}: use a PNG, JPG, MP3, WAV or M4A file", kind="reply")
    data = path.read_bytes()
    if suffix in AUDIO_TYPES:
        mime = AUDIO_TYPES[suffix]
    else:  # the bytes decide, since a JPG is sometimes saved as .png
        mime = "image/jpeg" if data.startswith(b"\xff\xd8") else "image/png"
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def describe(error):
    """An HTTP error from Agnes as a sentence."""
    try:
        detail = f"HTTP {error.code}: {error.read().decode(errors='replace')[:300]}"
    finally:
        error.close()
    if error.code == 401:
        return "Agnes rejected the API key (HTTP 401). Check AGNES_API_KEY in the .env file."
    if error.code == 429:
        return "Agnes says you are sending requests too fast (HTTP 429). Wait a minute and try again."
    return detail


class Agnes:
    def __init__(self, key, host=HOST, *, tries=1, retry_wait=20, queue_wait=65, busy_wait=65, poll_every=20,
                 ready_tries=10, ready_wait=30,
                 sleep=time.sleep, clock=time.monotonic, notify=None):
        """tries/retry_wait: how often, and after how many seconds, to repeat a text, image or
        download request that failed for a temporary reason. queue_wait: seconds between
        attempts while the free video queue is full (HTTP 503); busy_wait: after "too many
        requests" (HTTP 429). poll_every: seconds between video status checks. ready_tries /
        ready_wait: how often to fetch a finished video whose file is not there yet. notify(text)
        is told what the client is waiting for."""
        self.key, self.host = key, host
        self.tries, self.retry_wait, self.queue_wait, self.poll_every = tries, retry_wait, queue_wait, poll_every
        self.busy_wait, self.ready_tries, self.ready_wait = busy_wait, ready_tries, ready_wait
        self.sleep, self.clock = sleep, clock
        self.notify = notify or (lambda text: None)

    # ---- transport ------------------------------------------------------------

    def _send(self, url, body=None, *, auth=True, timeout=60, raw=False):
        """One request. Returns parsed JSON, or the bytes if raw. Raises AgnesError."""
        headers = {"User-Agent": USER_AGENT}
        if auth:  # download links are public: the key is never sent to them
            headers["Authorization"] = f"Bearer {self.key}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                         headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read()
        except urllib.error.HTTPError as error:
            raise AgnesError(describe(error), code=error.code, kind="http") from None
        except NETWORK_ERRORS as error:
            raise AgnesError(f"Can't reach Agnes: {error}", kind="network") from None
        if raw:
            return data
        try:
            return json.loads(data)
        except ValueError as error:
            raise AgnesError(f"Agnes sent a reply that can't be read: {error}", kind="reply") from None

    @staticmethod
    def _temporary(error):
        return error.kind == "network" or error.code in RETRY_CODES

    def _repeat(self, action, tries, wait):
        """Run action(), trying again after `wait` seconds if the problem looks temporary."""
        for attempt in range(1, tries + 1):
            try:
                return action()
            except AgnesError as error:
                if attempt == tries or not self._temporary(error):
                    raise
                problem = f"Agnes is busy (HTTP {error.code})" if error.code else "Can't reach Agnes"
                self.notify(f"{problem}. Trying again in {wait}s ({attempt}/{tries - 1})")
                self.sleep(wait)

    def _read(self, reply, *path):
        """reply[path...], or an AgnesError if Agnes sent something of the wrong shape."""
        try:
            for step in path:
                reply = reply[step]
            return reply
        except (KeyError, IndexError, TypeError):
            raise AgnesError(f"Agnes sent a reply that can't be read: {str(reply)[:200]}", kind="reply") from None

    # ---- text and images ------------------------------------------------------

    def chat(self, system, user, max_tokens=4096):
        body = {"model": MODEL, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        reply = self._repeat(lambda: self._send(self.host + "/v1/chat/completions", body, timeout=180),
                             self.tries, self.retry_wait)
        return self._read(reply, "choices", 0, "message", "content")

    def image(self, prompt, *, model=IMAGE_MODEL, ratio="3:4", references=()):
        """The URL of one generated image. references: images (data: URIs, see data_uri, or public
        URLs) to base it on. With several, say in the prompt what each one is for."""
        if len(references) > FREE_IMAGE_REFS:  # checked before sending: the 4th and later cost money
            raise AgnesError(f"a still can use at most {FREE_IMAGE_REFS} reference images on the free tier", kind="reply")
        extra = {"response_format": "url"}
        if references:
            extra["image"] = list(references)
        body = {"model": model, "prompt": prompt, "size": "1K", "ratio": ratio, "extra_body": extra}
        reply = self._repeat(lambda: self._send(self.host + "/v1/images/generations", body, timeout=360),
                             self.tries, self.retry_wait)
        return self._read(reply, "data", 0, "url")

    # ---- video ----------------------------------------------------------------

    @staticmethod
    def video_payload(prompt, seconds, ratio, first_frame=None, images=(), *, last_frame=None, audios=(), seed=None):
        """The request body for one video. The inputs decide the mode:
        first_frame and/or last_frame -> keyframe (the video starts and/or ends on that picture);
        images (up to 5, <Picture N> in the prompt) and/or audios (up to 3, <Audio N>) -> reference;
        none -> text. Pictures and sounds are links or data: URIs (see data_uri)."""
        payload = {
            "model": VIDEO_MODEL,
            "prompt": prompt,
            "mode": "text",
            "seconds": str(seconds),  # the API wants a string
            "size": "720P",  # the only size the Flash model accepts
            "aspect_ratio": ratio,
        }
        frames = {key: value for key, value in (("first_frame", first_frame), ("last_frame", last_frame)) if value}
        if frames and (images or audios):
            raise AgnesError("a video starts or ends on a still, or uses reference pictures and sounds, not both", kind="reply")
        if len(images) > MAX_VIDEO_IMAGES:
            raise AgnesError(f"a video can use at most {MAX_VIDEO_IMAGES} reference images", kind="reply")
        if len(audios) > MAX_VIDEO_AUDIOS:
            raise AgnesError(f"a video can use at most {MAX_VIDEO_AUDIOS} reference sounds", kind="reply")
        if images or audios:
            payload["mode"] = "reference"
            if images:
                payload["images"] = list(images)
            if audios:
                payload["audios"] = list(audios)
        if frames:
            payload["mode"] = "keyframe"
            payload.update(frames)
            del payload["aspect_ratio"]  # Agnes refuses it here: the video follows the image's shape
        if seed is not None:
            payload["seed"] = int(seed)
        return payload

    def start_video(self, prompt, *, seconds, ratio, first_frame=None, last_frame=None, images=(), audios=(),
                    seed=None, wait_minutes=60):
        """Ask for a video, waiting out a full queue. Returns the video_id."""
        payload = self.video_payload(prompt, seconds, ratio, first_frame, images,
                                     last_frame=last_frame, audios=audios, seed=seed)
        deadline = self.clock() + wait_minutes * 60
        attempt = 0
        while True:
            attempt += 1
            try:
                task = self._send(self.host + "/v1/videos", payload)
            except AgnesError as error:
                # A reply we couldn't read is NOT retried: the video may have been accepted.
                if not self._temporary(error):
                    raise
                problem = error
            else:
                video_id = task.get("video_id") if isinstance(task, dict) else None
                if not video_id:
                    raise AgnesError(f"no video_id in reply: {str(task)[:300]}", kind="reply")
                return video_id
            wait = self.busy_wait if problem.code == 429 else self.queue_wait  # 429: slow down
            if self.clock() + wait > deadline:
                raise AgnesError(f"still busy after waiting {wait_minutes} min. Last reply: {problem}",
                                 code=problem.code, kind=problem.kind)
            reason = " says to slow down" if problem.code == 429 else "'s free video queue is full"
            self.notify(f"Agnes{reason} (HTTP {problem.code}). Tried {attempt} times, trying again in {wait}s.")
            self.sleep(wait)

    def await_video(self, video_id, *, timeout=1200, on_status=None):
        """Poll until the video is ready. Returns its download URL.

        on_status(status, progress, seconds_elapsed) is called after each check.
        """
        query = urllib.parse.urlencode({"video_id": video_id, "model_name": VIDEO_MODEL})
        start = self.clock()
        errors = 0
        while True:
            if self.clock() - start >= timeout:
                raise AgnesError(f"not finished after {int(timeout)}s (video_id {video_id})")
            self.sleep(self.poll_every)
            try:
                result = self._send(f"{self.host}/agnesapi?{query}")
            except AgnesError as error:
                if error.kind == "http" and error.code not in RETRY_CODES:
                    raise VideoFailed(str(error), code=error.code) from None
                errors += 1
                if errors >= MAX_POLL_ERRORS:
                    raise AgnesError(f"status check kept failing (video_id {video_id}): {error}") from None
                continue
            errors = 0
            result = result if isinstance(result, dict) else {}
            status = result.get("status")
            if status == "completed":
                if not result.get("url"):
                    raise AgnesError(f"finished but no download URL: {str(result)[:300]}")
                return result["url"]
            if status == "failed":
                raise VideoFailed(f"Agnes could not generate it: {result.get('error')}")
            progress = result.get("progress")
            elapsed = int(self.clock() - start)
            self.notify(f"{status or 'waiting'}" + (f" {progress}%" if progress is not None else ""))
            if on_status:
                on_status(status, progress, elapsed)

    # ---- files ----------------------------------------------------------------

    def download(self, url, kind, folder, name):
        """Save a generated "image" or "video" as folder/name_<timestamp>.<ext>. Returns the path.

        The link is public, so the API key is not sent. An error page or stub is refused.
        """
        if kind == "video":
            for attempt in range(1, self.ready_tries + 1):
                data = self._repeat(lambda: self._send(url, auth=False, timeout=300, raw=True), self.tries, self.retry_wait)
                if not (len(data) < 1024 and b"NoSuchKey" in data):
                    break
                # A finished video's file can take a few minutes to appear (seen live, 24 Dec 2026).
                if attempt == self.ready_tries:
                    raise AgnesError(f"the video is finished but its file is not ready yet. Link: {url}", kind="reply")
                self.notify(f"The video file is not ready yet, trying again in {self.ready_wait}s")
                self.sleep(self.ready_wait)
            if len(data) < 1024 or data[:1] in (b"{", b"<"):
                raise AgnesError(f"the download is not a video ({len(data)} bytes). Link: {url}", kind="reply")
            ext = ".mp4"
        else:
            data = self._repeat(lambda: self._send(url, auth=False, timeout=120, raw=True), self.tries, self.retry_wait)
            ext = ".jpg" if data.startswith(b"\xff\xd8") else ".png"
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{name}_{time.strftime('%Y%m%d-%H%M%S')}"
        for number in range(1, 1000):  # two results in the same second must not share a file
            path = folder / (stem + (f"-{number}" if number > 1 else "") + ext)
            try:
                with open(path, "xb") as f:  # "x": never overwrite an existing file
                    f.write(data)
                return path
            except FileExistsError:
                continue
        raise AgnesError("could not find a free file name to save the result", kind="reply")
