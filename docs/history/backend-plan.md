# Backend restructure: plan and vetting log

## Problems in the current layout

1. `studio/app.py` imports `batch_images`, `batch_videos` and `generate_prompts`, which are
   command-line scripts. The app depends on scripts, so the dependency points the wrong way.
2. Three separate hand-written HTTP clients (`call`, `generate`, `ask_agnes`), three download
   functions, and two retry loops (`batch_videos.submit` and `Studio.retry`).
3. `load_api_key()` calls `sys.exit`. A library must raise; the studio catches `SystemExit` to cope.
4. Callers catch `urllib.error.HTTPError`, `OSError`, `KeyError`... so every caller knows how
   the transport works.
5. Business rules sit in the HTTP routes (`choose_still`, `remove_media`, `open_folder`).
6. Shot-list parsing exists twice (`parse_shots`, and the regex in `generate_prompts`).
7. Tests patch module globals (`batch_videos.POLL_EVERY`, `Studio.retry.__defaults__`).

## Target layout

```
agnes/                  The Agnes service. Knows nothing about the CLI or the studio.
  config.py             paths, host, model names, load_api_key() (raises ConfigError)
  errors.py             AgnesError, ConfigError, VideoFailed
  client.py             class Agnes: chat, image, start_video, await_video, download
  shotlist.py           parse_shot_reply(): the text model's reply -> (outfit, shots)
cli/                    Command-line tools. Depend on agnes only.
  common.py             read_prompts, collect prompt files, exit-on-error wrapper
  images.py videos.py prompts.py
studio/                 The web app. Depends on agnes only.
  errors.py             NotFound, Invalid, Busy, Cancelled, JobError (one home)
  store.py jobs.py      unchanged in behaviour
  export.py             ffmpeg join + concat_line
  app.py                Studio: the workflows. Now also choose_still, remove_media, open_folder
  server.py             HTTP only: security checks, routing, static files
batch_images.py  batch_videos.py  generate_prompts.py  video_studio.py
                        thin entry scripts so every .bat file and README command still works
```

Interface of the deep module:

```python
Agnes(key, host=HOST, *, tries=1, retry_wait=20, queue_wait=65, poll_every=20,
      sleep=time.sleep, clock=time.monotonic, notify=None)
.chat(system, user)                      -> str
.image(prompt, *, model, ratio, reference=None) -> url
.start_video(prompt, *, seconds, ratio, first_frame=None, wait_minutes=60) -> video_id
.await_video(video_id, *, timeout=1200, on_status=None) -> url
.download(url, kind, folder, name)       -> Path
Agnes.video_payload(...)                 -> dict   (for --dry-run and tests)
```

Every failure is an `AgnesError` whose message is written for the user. Waiting, sleeping and
the clock are injected, so tests never patch globals and a studio job can pass `job.sleep`
(cancellable) and `job.say`.

## Vetting rounds

### Round 1: dependencies and cycles
- `agnes` imports nothing from `cli` or `studio`. `cli` and `studio` import only `agnes`.
  `Cancelled` lives in `studio`, so `agnes` can't depend on it.
- The new `agnes/` package replaces `agnes.py`; the old file must be deleted or the package
  is shadowed. `from agnes import MODEL, URL, load_api_key` (used by the live tests) is re-exported.
- Found: `read_prompts` is only a CLI concern, so it moves to `cli/common.py`.

### Round 2: behaviour preserved
- Keyframe videos still drop `aspect_ratio`; seconds is a string; size 720P; mode always set.
- Retries: studio keeps 3 tries / 20 s for text and images, 2 tries / 5 s for downloads;
  CLI images keep "no retry" (`tries=1`); video submit keeps the 65 s queue loop with a deadline;
  polling keeps 20 s / 10 consecutive errors / 1200 s.
- Found: an unreadable reply to a video *create* must not be retried (could submit twice), but
  an unreadable *poll* reply is tolerated. So errors carry a `kind` (`http`, `network`, `reply`).
- Found: the two prompt writers differ. The CLI demands exactly one OUTFIT line and strips
  `1)` numbering; the studio tolerates a missing outfit. One parser handles both numbering
  styles and returns the first outfit; the CLI keeps its own "no outfit" failure.

### Round 3: cancellation and threads
- Cancel works by `job.sleep` raising `Cancelled`. The client must not catch it: it only
  catches `urllib`/`OSError`/`ValueError`-type errors, never bare `Exception`.
- One `Agnes` object per job (cheap, holds no connection), so `sleep`/`notify` are per job.
- Found: `job.check()` used to run before each retry. Keep a check after the slow generate
  step and before saving, so a cancel during a long request still stops the job promptly.

### Round 4: tests
- `test_video_logic.py` becomes `test_client.py` and tests the seam directly (payload, submit,
  queue wait, deadline, bad request, poll failure/timeouts, download rejection, no key sent to
  the download link, chat and image parsing, retry on 503, `ConfigError`). Nothing patches globals.
- `test_studio.py` keeps all 19 tests; setup passes timings through `Studio(..., timing=...)`.
- Real-API scripts `test_connection.py` and `test_free_models.py` keep working: `agnes`
  still exports what they import. They must not be run again against the paid model.
- Found: `load_api_key` now raises `ConfigError` instead of exiting; the two live test scripts
  need to turn that into a clean message.

### Round 5: rollout safety
- No git repo: a tarball backup was taken first. `project.json` and every URL of the web API
  are unchanged, so no data migration and no change to `web/`.
- The running studio (started by me) keeps its old modules in memory. The new code is tested on
  a different port with a temporary project folder, and the running one is only stopped at the
  end if it has no job in progress.
- Entry scripts stay at the project root so `input/*.bat` and the README still work.
- Nothing in the plan calls the paid video model, and the tests use only the fake server.
