# Frames From Any Shot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A shot's video start frame and end frame can be any still in the project, picked from a collapsible tree on the shot card.

**Architecture:** Each shot stores `start_frame` and `end_frame` as still file paths (server-owned, like `stills`, and set only through `choose`). The old `end` index migrates to `end_frame` on load. The page builds a lazy `<details>` tree from the project it already holds.

**Tech Stack:** Python 3.9+ standard library and `unittest` with the fake Agnes server in `test/test_studio.py`. Plain ES modules and CSS in `studio/web/`, with no build step.

**Spec:** `docs/superpowers/specs/2026-12-24-frames-from-any-shot-design.md`

## Global Constraints

- Free only: at most one `first_frame` and one `last_frame` per video, and no new paid options.
- A frame is a still's `file` string exactly as stored in a shot's `stills` list. Never accept a path that isn't currently one of those.
- From references mode is unchanged: its Picture 1 is the shot's own chosen still.
- Keep each file's line endings: LF for `studio/*.py`, `test/test_studio.py` and `studio/web/**`; CRLF for `studio/web/app.css`. Write with `newline=""`.
- Commit only when the user asks. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A PUT of the tree (an ordinary text save, or one from an older open tab that doesn't know the new fields) must keep `start_frame` and `end_frame`. Test in Task 1.
2. A frame whose source shot is deleted entirely, not just its still, keeps working. Test in Task 2.
3. An old project whose `end` index is out of range opens without error, with `end_frame` None. Test in Task 1.
4. `choose` with a `file` like `../../agnes/config.py`, or another project's still, is refused with 400. Test in Task 2.
5. Two windows: after window A sets a frame, window B's next save must not undo it, and B shows it after sync. This holds because the server owns the field and `mergeServer` copies it. Checked in Task 3's browser step.

---

### Task 1: Store — fields, migration, project stills

**Files:**
- Modify: `studio/store.py` (`new_shot` ~line 113; shot normalization in `_load` ~line 336)
- Test: `test/test_studio.py`

**Interfaces:**
- Produces:
  - `new_shot(...)` includes `"start_frame": None, "end_frame": None` and no longer includes `"end"`.
  - `project_stills(project) -> dict[str, tuple[str, int]]`, a module function mapping each still file to `(shot id, still index)` for every shot in every video, in tree order.

- [ ] **Step 1: Write the failing tests**

```python
def test_old_end_index_becomes_end_frame(self):
    # write project.json by hand: shot s1a with stills [{"file": f0}, {"file": f1}] and "end": 1;
    # shot s2a with "end": 7 and one still
    shot1, shot2 = shots_of(self.call("GET", f"/api/projects/{pid}")[1])
    self.assertEqual((shot1["end_frame"], shot1["start_frame"]), (f1, None))
    self.assertIsNone(shot2["end_frame"])
    self.assertNotIn("end", shot1)

def test_saving_text_keeps_the_frames(self):
    # after choosing start_frame/end_frame (Task 2's API; until then set them in project.json),
    # put_tree that changes only the prompt and sends no frame fields
    self.assertEqual((shot["start_frame"], shot["end_frame"]), (f_a, f_b))
```

Also update `test_old_shots_get_the_new_fields` (line ~536): the field list `("end", "seed", "mode")` becomes `("start_frame", "end_frame", "seed", "mode")`, and the expected values become `(None, None, None, "start")`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest test.test_studio -k end_frame -k keeps_the_frames -v`
Expected: FAIL (`KeyError: 'end_frame'`).

- [ ] **Step 3: Implement**

- In `new_shot`, replace `"end": None` with `"start_frame": None, "end_frame": None`.
- In `_load`, before the `setdefault` loop for each shot:
  - `end = shot.pop("end", None)`;
  - if `end` is an int index into `shot["stills"]` and `end_frame` isn't set, set `end_frame` to that still's file.
- `_videos` needs no change: it reattaches old shots by id and never copies frame fields from the request.
- Add `project_stills`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m unittest discover -s test`
Expected: OK. `test_end_still_is_chosen_and_follows_removals` fails until Task 2 replaces it. Mark it `@unittest.skip("replaced in Task 2")` now.

- [ ] **Step 5: Commit** (when the user asks)

---

### Task 2: Backend — choose a frame, send it, record it

**Files:**
- Modify: `studio/app.py` (`choose` ~line 115, `remove_media` ~line 133, `_still_file`/`video_inputs` ~line 287–312, `_video_job` pending and take records ~lines 352–394)
- Modify: `studio/server.py:233-235` (pass `body.get("file")`)
- Test: `test/test_studio.py`

**Interfaces:**
- Consumes: `project_stills` (Task 1).
- Produces:
  - `Studio.choose(pid, sid, kind, index=None, file=None)`. The kinds are `"still"` and `"video"` (both take `index`, unchanged) and `"start_frame"` and `"end_frame"` (both take `file`; `None` clears). Any other kind, `"end"` included, raises `Invalid("no such version")`.
  - `POST …/choose` takes the body `{"kind": "start_frame" | "end_frame", "file": str | null}`.
  - Takes and pending tickets gain `"start_frame"` and `"end_frame"`: the file paths actually sent, or None.

- [ ] **Step 1: Write the failing tests** (delete the skipped `test_end_still_is_chosen_and_follows_removals`)

```python
def test_frames_come_from_any_shot(self):
    # project with 2 shots; 2 stills on s1a, 1 on s2a
    f_a, f_b = stills of s1a; f_c = still of s2a
    self.assertEqual(choose(s2a, "start_frame", f_a)[0], 200)
    choose(s2a, "end_frame", f_b)
    both = self.video(pid, "s2a", "start_end")
    self.assertEqual(both["first_frame"], data_uri_of(f_a))
    self.assertEqual(both["last_frame"], data_uri_of(f_b))
    take = shots_of(get(pid))[1]["videos"][-1]
    self.assertEqual((take["start_frame"], take["end_frame"]), (f_a, f_b))

def test_no_start_frame_means_the_chosen_still(self):
    # s1a with 2 stills, chosen 0, start_frame None -> first_frame is still 0's data URI;
    # take["start_frame"] == still 0's file

def test_choose_frame_refuses_files_outside_the_project(self):
    for bad in ("../../agnes/config.py", other_project_still, "output/x/images/none.png", 5):
        self.assertEqual(choose(s1a, "start_frame", bad)[0], 400, bad)
    self.assertEqual(choose(s1a, "end", 0)[0], 400)  # the old kind is gone

def test_clearing_a_frame(self):
    choose(s1a, "end_frame", f_a); shot = shots_of(choose(s1a, "end_frame", None)[1])[0]
    self.assertIsNone(shot["end_frame"])

def test_a_borrowed_frame_outlives_its_still_and_its_shot(self):
    choose(s2a, "end_frame", f_a)
    remove(s1a, "still", 0)                          # its still is gone from s1a
    self.assertEqual(self.video(pid, "s2a", "end")["last_frame"], data_uri_of(f_a))
    put_tree(project, drop shot s1a)                 # and now the whole shot is gone
    self.assertEqual(self.video(pid, "s2a", "end")["last_frame"], data_uri_of(f_a))

def test_a_frame_whose_file_is_deleted_is_refused_before_queuing(self):
    choose(s2a, "end_frame", f_a); delete the file on disk
    code, body, _ = post(s2a, "video", {"mode": "end"})
    self.assertEqual(code, 400)
    self.assertIn("end frame's file is gone", body["error"])
```

Update `test_every_video_mode_sends_local_files` so that `{"kind": "end", "index": 1}` becomes `{"kind": "end_frame", "file": <still 1's file>}`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m unittest test.test_studio -k frame -v`
Expected: FAIL (400 on `start_frame`, or `KeyError`).

- [ ] **Step 3: Implement**

- `choose`:
  - for a frame kind, check `file is None or (isinstance(file, str) and file in project_stills(project))`, else raise `Invalid("That still is not in this project")`;
  - then set `shot[kind] = file`.
- `remove_media`: delete the `end` adjustment lines and leave the frames alone.
- Replace `_still_file(shot, field)` with `_frame(shot, which) -> (file | None, data URI | None)`:
  - for `"start"`, use `start_frame`, else the chosen still's file;
  - for `"end"`, use `end_frame`;
  - if the file is set but missing on disk, raise `Invalid("The start frame's file is gone; pick another still.")`, or the same with "end".
- In `video_inputs`, use `_frame` for the start, end and start_end modes, keeping today's messages for a frame that isn't set. Reference mode keeps using the chosen still.
- Record the two files on the pending ticket and the take, the same way `seed` is recorded. A resumed job reads them from `pending`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `python -m unittest discover -s test`
Expected: OK.

- [ ] **Step 5: Commit** (when the user asks)

---

### Task 3: Page — the Frames tree

**Files:**
- Create: `studio/web/js/frames.js` (the tree, labels, lazy build)
- Modify: `studio/web/js/shot.js` (remove `endIndex` and the `.end-still` handler; `modeInfo` uses frames; the card's S/E badges)
- Modify: `studio/web/js/save.js:45` (`mergeServer` copies `start_frame`, `end_frame`; drop `end`)
- Modify: `studio/web/index.html` (replace `label.end-row` in the shot card template with `<details class="frames"><summary></summary><div class="frame-tree"></div></details>`)
- Modify: `studio/web/app.css` (CRLF), with styles for `.frames`, `.frame-tree`, `.frame-tile`

**Interfaces:**
- Consumes:
  - The shot fields `start_frame` and `end_frame` (Task 1).
  - `POST …/choose {kind: "start_frame" | "end_frame", file}` (Task 2), through `choose(id, kind, index)` in `shot.js`. Extend it to `choose(id, kind, index, file)` and send `{kind, index, file}`.
- Produces (`frames.js`):
  - `frameLabel(project, file, shotId) -> string` returns "this shot's still N", "shot S.K still N" (scene number and shot number in that video, then the still number, all 1-based; prefix the video title when the video isn't the open one), or "a still no longer on a shot".
  - `startFile(shot) -> string | null` returns `shot.start_frame`, else the chosen still's file.
  - `renderFrames(details, shotId)` fills the summary always, and the tree only when `details.open`. Call it from `updateCard`, and from a `toggle` listener on the details element.

- [ ] **Step 1: Implement `frames.js` and wire it in**

- The summary reads `Frames: start <label> · end <label | none>`.
- The tree is nested `<details>` for each video, scene and shot. Each still is a `<button class="frame-tile">` with a thumbnail and two small buttons, Start and End. A button whose still is the current start or end frame says Clear instead. The tile carries `data-badge` S, E or SE.
- Shots with no stills, and branches left empty by that, are skipped. The current shot's branch, and its scene and video, get `open`.
- When the chosen still stands in as the start frame, mark it S and add "(the shot's own still)".
- An orphaned frame, one that isn't in any shot's stills, goes first as "Start frame (no longer on a shot)" or "End frame (no longer on a shot)", with its thumbnail and Clear.
- Keep each card's open branches in a `Map` keyed by shot id, and restore them on rebuild.
- In `modeInfo`:
  - start, end and start_end use `startFile` and `end_frame`;
  - the reasons are "make a still or pick a start frame", "pick an end frame" and "needs a start and an end frame";
  - `sends` uses `frameLabel`, for example `Sends: shot 1.2 still 3 as the first frame and this shot's still 1 as the last · seed 7`.
- The card's own still thumbnails keep S and E marks only for frames whose file is one of this shot's stills.

- [ ] **Step 2: Run the offline suites**

Run: `python -m unittest discover -s test`
Expected: OK.

- [ ] **Step 3: Browser check against the demo studio** (`scratchpad/demo_studio.py <project path>`, port 8799, fake Agnes)

Check each of these:
- With two scenes of one shot each and a still on each, open the Frames box on shot 2.1. The tree shows both shots, and only 2.1's branch is open.
- Click End on shot 1.1's still. The summary reads `end shot 1.1 still 1`, and Start → end is enabled.
- Make the video. The logged payload's `last_frame` is shot 1.1's still, and there's no `aspect_ratio`.
- Remove shot 1.1's still. The tree shows "End frame (no longer on a shot)", and making the video still works.
- Reload: the frames are kept. Open a second window, set a frame in one window and type in the other. After sync, both show the frame.
- The console shows no errors.

- [ ] **Step 4: Commit** (when the user asks)
