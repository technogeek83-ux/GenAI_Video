# Studio structure: Project → Video → Scene → Shot

Goal: give the studio the structure a film crew uses, and the craft touches that make
AI video read as *directed* rather than generated.

## The hierarchy

| Level | What it is | What it holds |
|---|---|---|
| **Project** | The production, its "bible" | Title, character, wardrobe (outfit), look (style), cast references (face/outfit/style), still model |
| **Video** | One deliverable cut, e.g. "Teaser 16:9" or "Reel 9:16" | Title, idea, shape (ratio), default shot length, scenes, export |
| **Scene** | One continuous place and time | Heading ("Cherry grove, dusk"), setting and light, optional costume change, place references, shots |
| **Shot** | One camera setup | Action prompt, framing, camera movement, length, stills, takes (videos), chosen take |

Why the shape lives on the video: a still is made for one frame shape, and a vertical reel
needs its own stills. The project keeps a default shape for new videos.

## Craft added (the "sage" polish)

1. **Camera language per shot.** Framing (wide, medium, close-up…) goes into stills and
   videos; movement (push in, orbit, handheld…) goes into the video prompt only, because a
   still cannot move.
2. **Prompt inheritance.** Character → shot action → scene setting → framing → look →
   wardrobe (scene costume overrides the project's). Each layer is written once.
3. **Per-shot length** (4–12 s, or the video's default) and a running time per scene and video.
4. **Takes.** Every video of a shot is a take; you pick the one that goes into the cut.
5. **Timeline strip** for each video: one tile per shot, width by length, grouped by scene,
   showing what is still missing.
6. **AI breakdown.** "Write with AI" on a video writes scenes *and* shots, with framing and
   movement; on a scene it writes just that scene's shots, knowing the scene's setting.
7. **Export per video** from the chosen takes, in scene order, named after the video.

## Storage (project.json)

```json
{ "title": "...", "settings": {"image_model": "...", "ratio": "16:9", "seconds": 5},
  "story": {"character": "", "outfit": "", "style": ""},
  "references": [{"file": "...", "role": "face"}],
  "videos": [{ "id": "v1ab", "title": "Main cut", "idea": "", "ratio": "16:9", "seconds": 5,
      "scenes": [{ "id": "c1ab", "heading": "", "setting": "", "outfit": "", "references": [],
          "shots": [{ "id": "s1ab", "prompt": "", "framing": "", "movement": "", "seconds": null,
                      "stills": [], "chosen": null, "videos": [], "take": null, "pending": null }] }] }] }
```

Shot ids stay unique across the whole project, so every shot route keeps working unchanged
(`/api/projects/{p}/shots/{s}/...`). Export moves to `/api/projects/{p}/videos/{v}/export`.

## Vetting

**Pass 1 — data model.** Nested beats flat lists with parent ids: the browser edits a tree,
and order is just list order. Risk: moving a shot between scenes must keep its media → the
server rebuilds the tree from the browser's ids and reattaches media by shot id from
anywhere in the project. Ids must be unique per kind across the project (reject
duplicates). Removing a scene removes its shots from the board; files stay in the Library.

**Pass 2 — old projects.** `_load` migrates: top-level `shots` → one video "Main cut" with
one scene; `story.idea` → the video's idea; `settings.ratio/seconds` → the video's. The
legacy single `reference` migration stays. Nothing is deleted from disk. The Petals project
must open with its 4 stills, 4 videos and its export intact (check in the browser).

**Pass 3 — concurrency.** The browser PUTs the whole tree, so a job must never add shots
server-side while the browser holds an older tree. The AI writer therefore still returns
its result and the browser applies it (as today). Jobs only touch media fields of an
existing shot id, which the browser never sends, so they cannot clash. Export is a job
keyed by the video id (the job manager's `shot` slot), so two videos can export at once
but the same video cannot twice.

**Pass 4 — Agnes limits.** Seconds 4–12 as a string; keyframe mode must not send
`aspect_ratio` (client already handles it); reference video ≤ 5 public images; stills get
project references then scene references, capped at 5 in that order, and the UI says when
one is left out. Ratio and seconds now come from the shot's video and the shot. Writer
reply format gets a `SCENE:` line and `framing | movement | action` shots; the parser
falls back to plain lines so a sloppy free model still yields shots and nothing is lost.

**Pass 5 — UX and scope.** Progressive disclosure: the project bible and the writer are
collapsible; scene details open from the scene header; camera controls are two small
selects on each card. Every destructive action (delete video, delete scene, replace by AI)
asks first and says media stays in the Library. Not in scope: transitions, music, a
drag-and-drop timeline, duplicating a video for another shape.
