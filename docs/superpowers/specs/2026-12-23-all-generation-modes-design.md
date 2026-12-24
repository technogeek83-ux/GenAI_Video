# Every generation mode, a cleaner shot card, a tidier tree

Status: **draft for approval**. Nothing has been built.

## Why

The studio uses only part of what Agnes can do. A shot can't end on a chosen frame,
can't use sound, and can't use the user's own photos for a video. The image path quietly
breaks the "free models only" rule. The plan closes those gaps while staying free, offline
to test, and standard-library only.

## What Agnes offers (from the docs, checked 23 Dec 2026)

| Generation | Mode | Inputs | Limit | Format | Studio today |
|---|---|---|---|---|---|
| Image | text | prompt | | | yes |
| Image | with references | `extra_body.image[]` | no cap stated; **4th and later cost $0.003 each** | public URL or data URI | yes, but sends up to **5** (paid) |
| Video | text | prompt | | | yes |
| Video | keyframe: start | `first_frame` | 1 | URL or data URI (tested) | yes |
| Video | keyframe: **end** | `last_frame` | 1 | URL or data URI | **no** |
| Video | keyframe: **start + end** | both | 1 + 1 | URL or data URI | **no** |
| Video | reference: images | `images[]`, `<Picture N>` | 5 | URL or data URI (tested) | yes, but only stills Agnes made |
| Video | reference: **audio** | `audios[]`, `<Audio N>` | 3 | URL or data URI (tested) | **no** |
| Video | reference: **images + audio** | both | 5 + 3 | URL or data URI | **no** |
| Video | `seed` | integer | | | **no** |
| Video | `videos[]` | | not supported by Flash (HTTP 400) | | correctly unused |

Rules: keyframe can't use `images`/`audios`; reference can't use `first_frame`/`last_frame`;
text uses neither. Keyframe drops `aspect_ratio`, since the video follows the image's shape.

## Goals

1. Every row marked **no** becomes possible from the studio and the CLI.
2. Image references are capped at **3**, the free limit. The studio and the CLI have no option to send more, and nothing that costs money is offered anywhere.
3. Your own photos and audio can be used in every video mode (sent as data URIs, see Phase 0).
4. One clear way to make a video on the shot card, instead of three look-alike buttons.
5. A smaller, more obvious project tree.

Non-goals: paid models, video-to-video, a drag-and-drop timeline, a build step for the UI.
Anti-goals: any option that spends money, or that loses or rewrites a user's
`output/` data.

## Phase 0: live tests (done 24 Dec 2026, see `docs/agnes-api-notes.md`)

| Test | Result |
|---|---|
| `first_frame` as a data URI | works: the video starts on the exact image |
| `images` as a data URI | works |
| `audios` as a data URI | works: the test tone became the soundtrack |
| an Agnes still link 11 days old | can be gone (404); others 277 h old still opened |

Decisions that follow:

- **Every picture and sound goes to Agnes as a data URI read from the local file**, including
  stills Agnes made. No video ever depends on a stored Agnes link, so expiring links don't matter
  and your own photos and audio work in every mode. Stored `url` fields stay only as history.
- **Video submit backs off on HTTP 429** (too many requests, 65 s) and retries a full queue
  (HTTP 503) every 5 s, which got each test accepted within 11 minutes.
- **The downloader treats a small XML "NoSuchKey" page as "not ready yet"** and retries for a few
  minutes, instead of failing the take. A finished video's link can give that page for a few minutes.
- Requests carry files inline, so the existing 10 MB upload cap is kept (about 13.5 MB once encoded).

## Phase 1: client (`agnes/client.py`)

```python
video_payload(prompt, seconds, ratio, *, first_frame=None, last_frame=None,
              images=(), audios=(), seed=None)
```

- Mode is derived from the inputs: frames → `keyframe`, images/audios → `reference`,
  nothing → `text`. Mixing frames with references raises `AgnesError` before anything is sent.
- `MAX_VIDEO_IMAGES = 5`, `MAX_VIDEO_AUDIOS = 3`, `FREE_IMAGE_REFS = 3`.
- `image(..., references)` refuses more than 3 (`FREE_IMAGE_REFS`). There is no override.
- `data_uri` learns `.mp3 .wav .m4a`.
- `await_video` already sends `model_name` (needed for keyframe and reference). A test is added for it.

## Phase 2: data and workflows (`studio/store.py`, `studio/app.py`)

Shot gains (with defaults filled in `_load`, so old projects open unchanged):

```json
"start": null,      // index into stills, or null; replaces "chosen" (migrated)
"end":   null,      // index into stills, or {"file": ...} from the Library
"seed":  null,
"use_audio": true
```

Reference roles gain `"audio"` (music, a voice, ambience). Audio files are stored in
`input/references/` next to photos (`.mp3 .wav .m4a`, at most 10 MB). The project limits
are 5 photos (3 at most go into a still) and 3 audio files. Scenes keep places, and may add audio too.

`start_video(pid, sid, mode)` modes:

| Mode | Sends |
|---|---|
| `text` | prompt |
| `start` | first_frame = start still |
| `end` | last_frame = end still |
| `start_end` | both |
| `reference` | images (shot still + cast + places, ≤5) and audios (≤3), each with its role in the prompt |
| `resume` | unchanged |

`"keyframe"` stays as an alias for `start`, so pending tickets and saved takes still read.
Takes record the mode and seed they used. Validation runs before a job is queued: the mode
has its inputs, the counts fit, and every file exists on disk.

## Phase 3: shot card UI

Before: `Make still · Animate still · Animate from references · Video from text`.

After:

```
[ Make still ]  [ Make video ▾ ]          Make video: ( ) From text
                                                      (•) Start frame
 Stills:  [S] [ ] [E] [ ]                             ( ) Start → end
          click a still: Set start · Set end          ( ) End frame
                                                      ( ) From references
 Sends: start still · end still · 3/5 photos · 1/3 audio   Seed [     ] ↻
```

- One primary "Make video". The mode under it remembers the last one used per shot, and
  options are greyed out with the reason ("needs an end still") when their inputs are missing.
- Still thumbnails carry **S**/**E** badges. The viewer gains "Set as start / Set as end".
- A "Sends" line shows exactly what goes to Agnes, with counts against the limits, so
  left-out references are visible before generating, not after.
- The bible and scene panels list audio references with a play button.
- "Animate all" uses each shot's remembered mode.

`web/app.js` (1,301 lines) is split into plain ES modules with no build step:
`api.js`, `board.js` (project/video/scene), `shot.js`, `library.js`, `jobs.js`, `refs.js`, `app.js`.

## Phase 4: CLI

`cli/videos.py` gains `--first`, `--last`, `--image` (×5), `--audio` (×3) and `--seed`, and
infers the mode from them. `--dry-run` prints the payload. `cli/images.py` refuses more than 3 `--ref`.

## Phase 5: folders and files

| Now | After | Why |
|---|---|---|
| `batch_images.py`, `batch_videos.py`, `generate_prompts.py` at root | gone; `python -m cli images|videos|prompts` (`cli/__main__.py`) | 3 fewer root files that only forward |
| `video_studio.py` at root | `studio/__main__.py`; run as `python -m studio` | the app's entry belongs to the app |
| `web/` | `studio/web/` | the pages are part of the studio |
| `cli/python.bat`, `cli/ffmpeg.bat` | `setup/python.bat`, `setup/ffmpeg.bat` | they install things, they aren't CLI tools |
| `env_example.txt` | `.env.example` | the usual name, next to `.env` |
| `input/generate_*.bat` | unchanged, now calling `python -m cli …` | drag-and-drop keeps working |
| `docs/*.md` (4 past plans) | `docs/history/` | current docs stand out |
| `output/<project>/` | **unchanged** | see vetting pass 7 |

Root after: `README.md`, `.env.example`, `start_studio.bat`, `agnes/`, `cli/`, `studio/`,
`setup/`, `docs/`, `test/`, `input/`, `output/` (11 items, down from 14).
`test/test_layout.py` and the README change in the same commit.

## Order and sizing

This is a project. Each phase lands separately with its tests green: 0 → 1 → 2 → 4 → 3 → 5.
The folder moves come last, so the feature diffs stay readable.

## Vetting log (10 passes)

1. **API correctness.** Each payload was checked against the docs table. Found: keyframe tasks
   must be polled with `model_name`; the client already does this, but no test covers it, so one is added.
   Found: `last_frame` alone is allowed, so `end` is a real mode, not a variant of start_end.
2. **Cost.** Found: the current 5-image cap on stills means paying for references 4 and 5. Fixed
   by a hard 3-cap with no paid option. Only free models stay in the model lists. Probes use only the free video model, and only after you say yes.
3. **Reachability.** Found: "public URL" was the gating fact for every new video mode, and the
   code assumed stills' URLs never expire. Phase 0 tested it live: links can vanish, and data URIs work
   for frames, images and audio. So everything is sent inline from local files, and no link is relied on.
4. **Old data.** `chosen` becomes `start` with the same index. `"keyframe"` stays as an alias, so
   pending tickets resume after the upgrade. New fields default to null. The Petals project must open
   with every take and export intact (checked in the browser).
5. **Concurrency.** The new shot fields (`start`, `end`, `seed`, mode memory) are text-tree
   fields the browser PUTs. Jobs still write only media fields (`stills`, `videos`, `pending`).
   Found: deleting a still must shift or clear `start`/`end` server-side in the same mutate.
6. **Validation location.** Mode/input checks live in `Studio.start_video` (before queuing) and
   again in the client (last line of defence). The UI greys options only as a hint; it never
   enforces the rules.
7. **Folder move risk.** Moving projects to `output/projects/` was considered and dropped:
   `project.json` stores root-relative paths, so it would rewrite user data for no benefit.
   A project called "batch" already becomes `batch-2`, so there is no collision to fix.
   Code-only moves are safe: `config.py` is the single source of paths.
8. **Entry points.** Found: `start_studio.bat`, `input/*.bat`, the README and the PWA manifest all
   name scripts or paths. Every one is updated in the folder commit, and `test_layout` asserts the launchers'
   targets exist. Static file serving must follow `web/` to `studio/web/`.
9. **UI clarity.** Five video modes as five buttons would repeat today's confusion. One button with a
   remembered mode and a visible "Sends" line keeps the card small and makes the limits explicit.
   Keyboard and screen-reader labels are kept on the new menu.
10. **Testing and scope.** Every new mode gets a fake-server test in `test_client.py`/`test_studio.py`,
    plus a migration test. No live calls in the test suite. Cut from scope: seed sweeps, audio trimming,
    and a waveform view.

## Left to the builder

The exact menu markup and styles, module boundaries inside `app.js` beyond the list above,
and error wording (the existing plain-English tone stays).
