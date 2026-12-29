# Video Studio

Make short videos with Agnes AI's free models, from a browser window on your own PC.

## Set up (once)

You need Windows (with Microsoft Edge, which comes with it) and Python 3.9 or newer. The project
uses only Python's standard library, so there are no packages to install.

1. Clone or download this repository.
2. Double-click `start_studio.bat`. On the first run it installs Python 3.13 (for your user only)
   and [ffmpeg](https://ffmpeg.org) (for *Export cut*) with winget if they are missing; winget shows its terms in the window, so
   answer them there. Then it asks for your Agnes API key (from https://apihub.agnes-ai.com). The key
   is saved in `.env` in this folder, which git never uploads.

If winget cannot install Python, install it yourself from https://www.python.org/downloads/ (tick
*Add python.exe to PATH*) and double-click `start_studio.bat` again.

The key is read from `.env` in this folder, then `.env` in the folder above (older setups), then
the `AGNES_API_KEY` environment variable. `.env.example` shows the format. It stays on the
server side and is never sent to the browser.

## Start

Double-click `start_studio.bat`. The studio opens in its own Microsoft Edge app window (no
tabs or address bar), at http://127.0.0.1:8765. Keep the black window
open while you work; closing it stops the studio. Starting it again while it runs just opens
another window onto the same studio. From a terminal in this folder: `python -m studio`
(add `--tab` for a normal browser tab).

To install it like an app, with a Start menu entry: in Edge open *⋯ → Apps → Install this site
as an app*. The installed app is a
window onto the studio, so start the studio first (the `.bat`); it looks for port 8765.

## How it works

A project is organised the way a film crew works:

| Level | What it holds |
|---|---|
| **Project** | The *bible*: character, wardrobe, look, still model, and up to 5 cast reference photos (face, outfit, look) |
| **Video** | One cut you export, e.g. "Main cut 16:9" and "Reel 9:16": its own idea, shape and default shot length |
| **Scene** | One place and time: a heading, the setting and light, an optional costume change, place photos |
| **Shot** | One camera setup: the action, framing (wide, close-up…), camera move (push in, orbit…), length, stills and takes |

Each prompt is built from those layers, each written once: character, action, scene setting, framing,
camera move (videos only), look, then the wardrobe, worded so the outfit stays the same in every shot.

1. **Bible**: describe who is in it, what they wear and the look; add cast photos if you have them.
2. **Write with AI**: describe the video's idea. The text model breaks it into scenes and shots, with framing and camera moves. *Write shots* on a scene rewrites just that scene.
3. **Stills**: *Make still* for a shot, *Make stills* for a scene, or *Make all stills*. Make as many versions as you like and pick one.
4. **Animate**: *Make video* turns a shot into a take. Its menu picks how: from a start frame (marked S), from a start to an end frame (E), ending on a frame, from reference photos and sounds, or from the text alone; the line under it says exactly what is sent. The start and end frames can be any still in the project: open *Frames* on the shot and pick one from the tree (without a pick, a video starts on the shot's own still). A seed repeats a look. Make several takes and choose *Use this take in the cut*.
   Each shot's text box has two tabs: **Moment** (what is in the frame; stills are made from it) and **Motion** (the
   video prompt; its dot is green when your written prompt is used, amber when it was written for another mode).
   **Write prompt** (on the Motion tab) has the text model write the video prompt for the chosen mode,
   following [docs/video-prompt-guide.md](docs/video-prompt-guide.md): one camera move with a start and an end, motion
   that finishes, each `<Picture N>` and `<Audio N>` given its job, and no Sound line where the clip will be silent.
   You can edit it. *Make video* sends it while the shot stays in that mode; switch modes and it falls back to the
   built prompt until you write it again. A prompt you type yourself is used in every mode.
   **Approve** a still when it's right: *Animate all* only animates approved shots, so no slow video try goes on a
   shot that isn't ready. Approving a take marks it done. An approval follows the file, so picking another still
   or take drops it. Every still and take keeps a **recipe** (the exact prompt, model, seed, pictures and sounds
   sent, also saved as a `.json` beside the file): *Remake exactly* or *Remake, new seed* on a take uses it.
   *Start next shot here* on a take makes its last frame the next shot's start frame (needs ffmpeg).
   *Make character sheet* in the bible turns the character, outfit and cast photos into one front, side and
   full-body sheet, which becomes the first cast reference.
5. **Timeline**: the strip above the scenes shows every shot by length: green has a take, purple a still, amber is being made.
   **Rough cut** (needs ffmpeg) joins what exists now, takes, else stills held for the shot's length, else dark
   slates, with the video's **Music** underneath, in seconds and with no video tries. Set the **Tempo** (type it
   or press *Tap* in time) and the timeline shows each shot's length in bars; *Fit to bars* rounds shot lengths
   to whole bars.
6. **Export cut** (needs ffmpeg): joins the chosen take of every shot, in scene order, into `export\<video>-<time>.mp4`.
7. **Library**: everything under `output\`, with preview and download.

Older projects open as one video ("Main cut") with one scene; nothing is lost.

Videos are made one at a time. When Agnes's free video queue is full the studio keeps retrying for up
to an hour, and a video takes about 6 to 10 minutes once accepted. You can close the browser tab; jobs
carry on while the studio window stays open, and a video Agnes already accepted is picked up again if
you restart.

## Where things go

| Folder | What is in it |
|---|---|
| `input\` | Everything you give the tools. The two `.bat` files here are drag-and-drop launchers |
| `input\prompts\` | Prompt files, one prompt per line (`<topic>.txt`) |
| `input\briefs\` | Story scripts that `python -m cli prompts` turns into prompt files |
| `input\references\` | Reference photos: faces, outfits, places (studio uploads land here) |
| `input\_archive\` | Old versions kept out of the way |
| `output\<project>\` | A studio project: `project.json`, `images\`, `videos\`, `export\` |
| `output\batch\<name>\` | Results of the command-line tools, one folder per prompt file |
| `output\_trash\` | Deleted projects (move one back to restore it) |
| `docs\` | Agnes API notes and the current design; `docs\history\` holds past plans and the reorganization log |
| `test\` | Free offline tests. `test\live\` holds the ones that call Agnes |
| `setup\` | `python.bat` and `ffmpeg.bat`: install Python and ffmpeg with winget when missing (the `.bat` launchers call them) |

Naming: prompt files `<topic>.txt`; results `<name>_NN_<timestamp>.<ext>`. Folder paths are defined once,
in `agnes\config.py`; `python test\test_layout.py` fails if the layout drifts.

## Code layout

| Folder | Role |
|---|---|
| `agnes\` | The Agnes service: `Agnes` client (text, image, video, download), settings, errors. Depends on nothing else here |
| `cli\` | The command-line tools, run as `python -m cli <tool>`. Use `agnes` only |
| `studio\` | The web app, run as `python -m studio`: `launch.py` start-up, `app.py` workflows, `store.py` projects, `jobs.py` background jobs, `server.py` HTTP, `web\` the browser pages (`web\js\` the scripts). Uses `agnes` only |

More in `docs\history\backend-plan.md` and `docs\history\studio-structure-plan.md`.

## Command-line tools

Run from this folder. Add `--help` after the tool for its options.

| Command | Use |
|---|---|
| `python -m cli images` | Images from prompt files (drag onto `input\generate_images.bat`) |
| `python -m cli videos` | Videos from prompt files (drag onto `input\generate_videos.bat`). `--first`/`--last` start or end on a picture, `--image` (up to 5) and `--audio` (up to 3) add references, `--seed` repeats a look; `--dry-run` shows what would be sent |
| `python -m cli prompts` | Turn a script in `input\briefs\` into a prompt file in `input\prompts\` |

## Tests

```
python test\test_studio.py            studio, against a fake Agnes (free)
python test\test_client.py            the Agnes client: retries, queue, polling (free)
python test\test_cli.py               the video tool's options, dry run only (free)
python test\test_layout.py            the folder layout (free)
python test\live\test_connection.py   one real request to check your key
python test\live\test_free_models.py  real requests to each free model
```

## Free tier notes

Only free models are used: `agnes-3.0-flash` (text), `agnes-image-2.5-flash` / `2.1` / `2.0` (stills)
and `agnes-video-2.5-flash` (video, free during Agnes's promotion). Prices were checked on
11 December 2026 and can change.
