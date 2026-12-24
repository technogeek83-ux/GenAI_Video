# Agnes API: what was tested live

## 23 December 2026 (Phase 0 probes)

| Test | Result |
|---|---|
| Old still links still open? | **Not reliably.** Of 15 stored still links, one from 12 Dec (11 days) returned 404; others up to 277 h old returned 200. Links can vanish with no fixed lifetime, so check a link (HEAD) before sending it. |
| `keyframe`, `first_frame` as a data URI | **Works** (third run, 24 Dec). The video's first frame is the test image, pixel for pixel. |
| `reference`, `images` as a data URI | **Works.** The video is a sky in the test image's blue and orange, as the prompt asked. |
| `reference`, `audios` as a data URI | **Works.** The soundtrack is the 440 Hz test tone: within 3 dB of the tone file, while the image-only video has almost none at 440 Hz (-62 dB). |

The probe script sends a 640x360 gradient PNG and a 5-second 440 Hz tone, with no user photos.
Retry at a quieter time (the queue is often full in the afternoon and evening, UTC+8).

### Retry, 23 Dec (6 hours, ending about 21:00 by Agnes request ids)

All three data-URI tests got the same answer: **queue full** (HTTP 503 `video_queue_full`).
Each one retried about once a minute for 6 hours in total, and none was accepted.
Whether Agnes accepts data URIs for video is still unknown.

### Third run, 24 Dec 2026, 12:10 to 12:46 (local time): all three accepted

Script fixed: it now prints every try (before, it printed every 100th, which looked like a hang),
retries every 5 s, waits at most 20 s for each answer, and saves results as they come in.

| Test | Tries before accepted | Wait | Video ready |
|---|---|---|---|
| first_frame data URI | 68 | 6 min | yes |
| images data URI | 92 (several HTTP 429, waited 65 s) | 11 min | yes |
| audios data URI | 64 (several HTTP 429) | 9 min | yes, about 5 min after accepted |

Each video is 1280x720, 4.48 s long, and has a sound track (even without audio input, at -91 dB, silent).

Also seen:
- **Fast retries get HTTP 429** ("too many requests") after about 10 tries at 5 s. Backing off
  65 s on 429 and 5 s on 503 got each request accepted within 11 minutes.
- **A finished video's link can return "NoSuchKey" for a few minutes** while HEAD already says 200.
  The first two GETs after completion got a 129-byte XML error; a few minutes later the same link
  downloaded fine. The downloader must treat that error page as "not ready yet" and retry.
