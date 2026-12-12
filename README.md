# Video Studio

Make short videos with Agnes AI's free models, from a browser window on your own PC.

## Start

Double-click `start_studio.bat` (or run `python video_studio.py`). The studio opens at
http://127.0.0.1:8765. Keep the black window open while you work; closing it stops the studio.

Your API key goes in `C:\workspace\.env` (one folder above this project):

```
AGNES_API_KEY=sk-...
```

`env_example.txt` shows the format. The key stays on the server side and is never sent to the browser.

## How it works

1. **Story**: describe an idea, then *Write shots with AI*. The text model writes a shot list and designs one outfit that is repeated in every shot.
2. **Reference photo** (optional): choose a clear photo of one person so every still keeps the same face.
3. **Stills**: *Make still* for a shot, or *Make all stills*. Make as many versions as you like and pick one.
4. **Animate**: *Animate still* turns the chosen still into a video. *Video from text* skips the still.
5. **Library**: everything under `output\`, with preview and download.
6. **Export movie** (needs ffmpeg): joins the latest video of every shot into one file.

Videos are made one at a time. When Agnes's free video queue is full the studio keeps retrying for up
to an hour, and a video takes about 6 to 10 minutes once accepted. You can close the browser tab; jobs
carry on while the studio window stays open, and a video Agnes already accepted is picked up again if
you restart.

## Where things go

| Folder | What is in it |
|---|---|
| `input\` | Everything you give the tools. The two `.bat` files here are drag-and-drop launchers |
| `input\prompts\` | Prompt files, one prompt per line (`<topic>.txt`) |
| `input\briefs\` | Story scripts that `generate_prompts.py` turns into prompt files |
| `input\references\` | Reference photos: faces, outfits, places (studio uploads land here) |
| `input\_archive\` | Old versions kept out of the way |
| `output\<project>\` | A studio project: `project.json`, `images\`, `videos\`, `export\` |
| `output\batch\<name>\` | Results of the command-line tools, one folder per prompt file |
| `output\_trash\` | Deleted projects (move one back to restore it) |
| `docs\` | Plans and the reorganization log |
| `test\` | Free offline tests. `test\live\` holds the ones that call Agnes |

Naming: prompt files `<topic>.txt`; results `<name>_NN_<timestamp>.<ext>`. Folder paths are defined once,
in `agnes\config.py`; `python test\test_layout.py` fails if the layout drifts.

## Code layout

| Folder | Role |
|---|---|
| `agnes\` | The Agnes service: `Agnes` client (text, image, video, download), settings, errors. Depends on nothing else here |
| `cli\` | The command-line tools. Use `agnes` only |
| `studio\` | The web app: `app.py` workflows, `store.py` projects, `jobs.py` background jobs, `server.py` HTTP. Uses `agnes` only |
| `web\` | Browser pages |

The `.py` files in the project root are thin entry points. More in `docs\backend-plan.md`.

## Command-line scripts (still work)

| Script | Use |
|---|---|
| `batch_images.py` | Images from prompt files (drag onto `input\generate_images.bat`) |
| `batch_videos.py` | Videos from prompt files (drag onto `input\generate_videos.bat`) |
| `generate_prompts.py` | Turn a script in `input\briefs\` into a prompt file in `input\prompts\` |

## Tests

```
python test\test_studio.py            studio, against a fake Agnes (free)
python test\test_client.py            the Agnes client: retries, queue, polling (free)
python test\test_layout.py            the folder layout (free)
python test\live\test_connection.py   one real request to check your key
python test\live\test_free_models.py  real requests to each free model
```

## Free tier notes

Only free models are used: `agnes-3.0-flash` (text), `agnes-image-2.5-flash` / `2.1` / `2.0` (stills)
and `agnes-video-2.5-flash` (video, free during Agnes's promotion). Prices were checked on
11 December 2026 and can change.
