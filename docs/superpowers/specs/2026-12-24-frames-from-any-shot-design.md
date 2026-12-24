# Start and end frames from any shot's still

## Intent

A video's start frame and end frame can be any still in the project, not only the shot's own.
The user picks them from a collapsible tree of every still in the project, on the shot card.

## Goals

- Every shot card has a tree: **Video › Scene › Shot › its stills** (thumbnails), covering all
  videos in the project. The current shot's branch starts open; the rest start folded.
- From the tree, a still can be set as the shot's **start frame** or its **end frame**, and either
  can be cleared.
- The Start frame, Start → end and End frame modes use those frames.
- Existing projects open unchanged: what they would send today, they still send.

## Non-goals

- No new paid options and no new limits: a video still sends at most one first frame and one last
  frame (free model `agnes-video-2.5-flash`).
- From references mode is unchanged. Its Picture 1 stays the shot's own chosen still.
- Stills are not copied or moved between shots.

## Anti-goals

- Removing a still from a shot must never silently change, or break, what another shot sends.
- A frame must never point at a file outside the project.

## Approaches

- **A. Store the still's file (chosen).** Each shot has `start_frame` and `end_frame`, each
  holding a still's file path. Removing a still from a shot leaves its file in the project's
  `images` folder (it already does), so a borrowed frame keeps working and nothing is renumbered.
- B. Store a shot id and still number. Breaks when that shot's stills are renumbered, and every
  shot pointing at it would have to be fixed up.
- C. Copy the still into the shot that uses it. Duplicates stills, and a new version of the
  original wouldn't carry over.

## Design

### Data (`studio/store.py`)

- A shot gains `start_frame: None` and `end_frame: None`. Each is a still's `file` path exactly as
  it is stored in some shot's `stills` list.
- `end` (an index into the shot's own stills) goes. On load, an old `end` that points at a real
  still becomes `end_frame` = that still's file, and `end` is dropped. A bad index is dropped too.
- `chosen` keeps its meaning: the shot's own still, used as its thumbnail and for From references
  mode.
- The start frame a video uses is `start_frame` if set, otherwise the chosen still. So shots with
  no `start_frame` behave as they do today.

### Backend (`studio/app.py`)

- `choose(pid, sid, kind, ...)` takes the kinds `"start_frame"` and `"end_frame"`, with a `file`
  (or `None` to clear). `"end"` is removed from the public API, and the web page is the only
  caller.
- Setting a frame is refused (`Invalid`, "That still is not in this project") unless `file` is
  currently the `file` of a still on some shot in the same project.
- Once set, a frame stays valid while its file exists, even if that still is later removed from
  its shot.
- `video_inputs`:
  - Start frame: `start_frame`, else the chosen still.
  - End frame: `end_frame`.
  - If a frame's file is missing on disk, refuse before queuing: "The start (or end) frame's file
    is gone; pick another still."
  - All other checks and messages stay as they are.
- `remove_media` no longer adjusts `end` (it's gone). It never touches `start_frame` or
  `end_frame`.
- Takes and pending tickets also record which files were used as the start and end frames, so a
  take shows what it was made from.
- The project view sent to the page needs nothing extra: the page builds the tree from the
  project it already has.

### Page (`studio/web/js/`)

- The shot card replaces the **End still** menu with a collapsible **Frames** tree (nested
  `<details>`/`<summary>`), under the mode menu.
  - The Frames box starts folded, and its summary names the current picks (for example "Frames:
    start shot 1.2 still 3 · end none").
  - The tree is built only when the box is opened, and rebuilt on updates only while it is open
    (my call: otherwise every card would draw every still in the project).
  - One branch per video, then scene, then shot (labelled like "Shot 1.2"). Each shot lists its
    stills as small thumbnails.
  - Shots with no stills are left out, and so are branches with nothing under them.
- Each thumbnail in the tree has two small buttons, **Start** and **End**. The current start and
  end frames are marked S and E, as the card's own thumbnails are today. A marked thumbnail's
  button changes to **Clear**.
  - When nothing is picked as the start frame, the chosen still is marked S, with the note "(the
    shot's own still)".
- A frame whose still was removed from its shot shows at the top of the tree as "Start frame (no
  longer on a shot)" or "End frame (no longer on a shot)", with its thumbnail and Clear.
- The mode menu and the Sends line use the frames, and the Sends line names their source, for
  example "Sends: shot 1.2 still 3 as the first frame and this shot's still 1 as the last". A
  greyed-out mode's reason becomes "pick an end frame" when no end frame is set.
- The card's own still thumbnails keep their S and E marks only for frames that come from this
  shot.

### Tests

- `test/test_studio.py`:
  - set a start frame and an end frame from another shot, and check the payload's `first_frame`
    and `last_frame` come from those files;
  - setting a file that isn't in the project is refused, and so is a path outside the project;
  - clearing a frame works;
  - removing the source still from its shot leaves the borrowed frame working;
  - a deleted file is refused before queuing;
  - an old project's `end` index migrates to `end_frame`;
  - with no `start_frame`, the chosen still is the first frame.
- Browser check against the demo studio: pick a still from another scene as the end frame, check
  the logged payload, reload, and check that the frames are kept.

## Left to the builder

- Exact styling of the tree, the thumbnail size, and where the Start, End and Clear buttons sit.
- Whether the tree's open and folded state survives a re-render. It should; keep it per card, in
  memory.
