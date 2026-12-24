# Phase 2: studio data and workflows — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The studio can make every video mode from a shot (text, start, end, start → end, references with pictures and sounds), sending local files, with a seed.

**Architecture:** `studio/store.py` holds the data rules (shot fields, reference kinds, uploads). `studio/app.py` builds the inputs for each mode from local files (data URIs) and calls the Phase 1 client. The HTTP API keeps its routes; the browser (Phase 3) uses the new fields.

**Tech Stack:** Python standard library, `unittest`, the fake Agnes in `test/test_studio.py`.

**Spec:** `docs/superpowers/specs/2026-12-23-all-generation-modes-design.md` (Phase 2)

## Global Constraints

- Free only: a still sends at most 3 photos, and never any sound.
- Video: at most 5 pictures and 3 sounds; frames and references never mix.
- Every picture and sound is sent as a data URI from the local file. A stored Agnes `url` is never sent.
- Old projects open unchanged: new fields get defaults in `_load`, and nothing is renamed.

## Decisions (builder's call, differs from the spec)

- **`chosen` stays and means the start still.** The spec renamed it to `start`. Keeping it avoids a migration of `project.json`, the web page and pending videos, and changes no behaviour.
- **One sound role, `sound`** ("the sound: use this audio"), instead of music/voice/ambience. Phase 3 can add more roles later.

## Data

Shot gains `end: null` (an index into `stills`), `seed: null` (0 to 2147483647) and `mode: "start"` (the last video mode, which the browser remembers per shot). The browser may set `seed` and `mode` through the tree PUT. `end` is set with `POST …/choose {"kind": "end", "index": n|null}`.

Video modes: `text`, `start`, `end`, `start_end`, `reference`, `resume`. `keyframe` is an alias for `start`, so old buttons and pending tickets keep working.

References: `{"file", "role"}`. Role `sound` needs an `.mp3 .wav .m4a` file; every other role needs a PNG or JPG. A list holds at most 5 photos and 3 sounds. Uploads accept audio (sniffed: `ID3` or an MPEG frame header for MP3, `RIFF….WAVE`, `….ftyp` for M4A), up to 10 MB. `GET /api/references` items gain `"kind": "photo"|"sound"`.

---

### Task 1: Store — shot fields, sound references, uploads

**Files:** `studio/store.py`, `studio/server.py` (`.m4a` content type). Test: `test/test_studio.py`.

- [ ] Tests:
  - `test_old_shots_get_the_new_fields`: a saved shot without them loads with `end None, seed None, mode "start"`.
  - `test_seed_and_mode_are_editable`: a PUT with `seed 42, mode "end"` is saved; seed `-1`, `"x"` or `True`, or an unknown mode → 400.
  - `test_sound_upload_and_references`: an MP3 upload works and lists as kind `sound`; a sound with role `face` → 400; a PNG with role `sound` → 400; 6 photos → 400; 4 sounds → 400; 5 photos plus 3 sounds → saved.
  - `test_shot_references_by_kind`: `shot_references(project, scene, kind="sound")` returns only sounds, and `kind="photo"` (the default) only photos.
- [ ] Run `python test\test_studio.py` → the new tests fail.
- [ ] Implement `shot_references(project, scene, limit=MAX_REFERENCES, kind="photo")`, `MAX_SOUNDS = 3`, `SOUND_SUFFIXES`, `sniff_sound(data) -> "mp3"|"wav"|"m4a"|None`, and the `_references` and `save_reference` changes.
- [ ] Run → pass.

### Task 2: Studio — end still, the new modes, seed

**Files:** `studio/app.py` (`choose`, `remove_media`, `start_video`, `_video_job`, `video_inputs`). Test: `test/test_studio.py`.

**Interfaces — Produces:** `Studio.video_inputs(project, scene, shot, mode) -> dict` of the `start_video` keyword arguments (`first_frame`, `last_frame`, `images`, `audios`), with a prompt prefix that names the pictures and sounds. It raises `Invalid` with a user sentence when an input is missing.

- [ ] Tests:
  - `test_end_still_is_chosen_and_follows_removals`: choose end 1, remove still 0 → end 0; remove that still → end None; `index None` clears it.
  - `test_every_video_mode_sends_local_files`: one shot with 2 stills (start 0, end 1) and `seed 7`. `start` → `first_frame` is a `data:image/png` URI, with no `last_frame`. `end` → only `last_frame`. `start_end` → both. Every payload has seed 7. Each take records its `mode` and `seed`.
  - `test_modes_refuse_missing_inputs`: no stills → `start`, `end`, `start_end` and `reference` → 400 with a reason. With a still but no end → `end` → 400.
  - `test_reference_video_uses_my_photos_and_sounds`: an uploaded photo (role face), an uploaded sound and a chosen still → `images` = [still, photo] as data URIs, `audios` = [sound]. The prompt has `<Picture 1> is this shot's own picture`, `<Picture 2> is the person's face` and `<Audio 1> is the sound`. Without stills, a photo alone is enough.
  - `test_keyframe_is_still_accepted`: mode `keyframe` → payload `first_frame`; the take's mode is saved as `start`.
  - Update `test_video_from_a_still_and_from_text` (first_frame is now a data URI) and replace `test_video_from_references_uses_generated_stills_only` with the photo/sound test above.
- [ ] Run → fail. Implement. Run → pass.
- [ ] Run every offline suite (`test_client`, `test_studio`, `test_layout`). Check line endings match git (`git diff --stat` shows only real changes).
