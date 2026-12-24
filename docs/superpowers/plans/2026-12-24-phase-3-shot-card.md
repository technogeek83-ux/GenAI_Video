# Phase 3: shot card UI — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The shot card offers every video mode through one Make video button, shows what will be sent, and lets you pick an end still, a seed and sound references.

**Architecture:** Only `web/` changes. The server API is the one Phase 2 built: shot fields `end`, `seed` and `mode`; `POST …/choose {"kind": "end"}`; references with role `sound`; and modes `text`, `start`, `end`, `start_end` and `reference`.

**Tech Stack:** Plain HTML, CSS and JavaScript, with no build step. Checked by hand in the browser pane against a temporary studio on its own port, with a fake Agnes and none of your projects.

**Spec:** `docs/superpowers/specs/2026-12-23-all-generation-modes-design.md` (Phase 3)

## Decisions (builder's call)

- The mode picker is a native `<select>` next to a primary **Make video** button. It is keyboard and screen-reader friendly without custom menu code. Options whose inputs are missing stay visible but are disabled, with the reason in their label.
- The end still is picked with a small **End still** select under the stills (None, Still 1…n). The thumbnails show **S** and **E** badges.
- Splitting `app.js` into modules comes last, as its own commit, after the features are checked.

## Tasks

### Task 1: Make video + mode picker + Sends line + seed (`index.html`, `app.js`, `app.css`)
- Replace the `animate`, `ref-video` and `text-video` buttons with a `select.video-mode` and a `button.make-video`. Check again stays.
- `emptyShot` gains `end: null, seed: null, mode: "start"`. `editable()` sends `seed` and `mode`. `mergeServer` copies `end`.
- Modes and labels: `start` "Start frame", `start_end` "Start → end", `end` "End frame", `reference` "From references", `text` "From text". When the shot's mode can't run, the menu shows the first mode that can, without saving it.
- The Sends line (`p.sends`) says what goes to Agnes for the selected mode, for example "Sends: still 1 as the first frame", "Sends: this shot's still, 2 of your photos, 1 sound" or "Sends: the prompt only". When something is left out, it says "(N left out: Agnes takes 5 pictures and 3 sounds)".
- Seed: `input.seed` (number, 0–2147483647, placeholder "Random"). An empty box means null.
- "Animate all" uses each shot's mode when it can run, otherwise start (if the shot has a still) or text.

### Task 2: End still (`app.js`, `app.css`)
- `select.end-still` under the stills strip: None, Still 1…n. Changing it posts `choose {kind: "end", index}`.
- The thumbnails get `data-badge` S, E or SE. The CSS draws a small corner label.

### Task 3: Sound references (`index.html`, `app.js`)
- The upload input accepts `audio/mpeg, audio/wav, audio/x-wav, audio/mp4, .m4a`.
- The reference picker lists sounds from `/api/references` (kind `sound`) as tiles with an audio icon and the file name.
- A sound in a reference list shows `<audio controls>` and the fixed role "Sound", with no role menu.
- Limits are counted per kind: 5 photos and 3 sounds per list. The cast hint says a still uses only the first 3 photos.

### Task 4: Check in the browser
- Start a temporary studio (its own root, fake Agnes, port 8799). Try each mode, the end still select, the seed, a sound upload and the play button. Confirm the payloads the fake Agnes received.

### Task 5: Split `app.js` into ES modules (separate commit)
- `web/js/`: `util.js` (helpers, api, toast, dialogs), `state.js` (state and tree helpers), `save.js`, `refs.js`, `board.js` (workspace, videos, scenes, timeline), `shot.js`, `jobs.js`, `library.js`, `main.js` (start). `index.html` loads `<script type="module" src="/js/main.js">`.
- Behaviour is unchanged: re-run Task 4's checks.
