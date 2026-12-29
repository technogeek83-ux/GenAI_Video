# Studio rework plan

## Goal

Make Studio the best tool for one person to direct a short AI film on free or cheap models: plan it like a crew, see the cut early, spend slow generations only on shots that are ready, and be able to repeat any result.

**How we'll know it's better:**
- A 30-second, 6-shot film goes from idea to a watchable animatic in under 15 minutes, before any video is made.
- Fewer wasted tries: the share of takes you keep goes up (Studio counts it).
- Any take can be remade from its record alone.
- When the Agnes promotion ends, switching provider is a setting, not a rewrite.

## What to borrow

| From | Idea | Why it matters here |
|---|---|---|
| Higgsfield Video Engineer | A process with gates: story → beat sheet → styleframes → animatic → final → QA | Free video takes 6–11 min a try. Gates stop you spending tries on shots that aren't ready |
| Higgsfield Video Engineer | Judge the rough cut under music, not frames one by one | Pacing problems only show in sequence |
| Higgsfield Video Engineer | Deterministic, resumable work; a fresh-eyes review pass | Seeds and a saved record make any take repeatable |
| Higgsfield Video Engineer | Made for agents: one install gives an agent the tools and the process | Claude can already write prompts; it should be able to run the whole studio |
| ComfyUI | Every output carries the exact recipe that made it | "Remake this take" and "what did I send?" become one click |
| ComfyUI | One app, many models, through a local API | Agnes free tier is a promotion and may end. Local Wan or Qwen Cloud should plug in |
| ComfyUI | Templates | New projects start from a working film, not a blank page |

**Not borrowing:** ComfyUI's node graph (Studio's crew metaphor is easier for directing), or Higgsfield's code-rendered frames (we generate footage).

## Design rules for every step

- **The shot card stays one screen.** New controls go in the existing fold-outs (Frames, Video prompt), or on the timeline, not as new rows of buttons.
- **One obvious next action per shot.** The primary button follows the stage: Make still → Approve → Write prompt → Make video → Approve take.
- **Never spend a try silently.** Anything that queues video says how many tries it will use and roughly how long.
- **Plain words.** Keep Studio's current style: no jargon in labels, and say what will be sent.
- **Old projects open unchanged**, as they do today.
- **Standard library only.** No Python packages to install; ffmpeg stays the one outside tool, and stays optional for anything but export, animatic and frame extraction.

## The rework

### 1. Recipes on every take
Takes already save mode, seconds, seed and frames in `project.json`. Add what's missing: the exact prompt sent, provider and model, ratio, and the file and hash of every picture and sound. Also write it as a sidecar `<take>.json` next to the file, so a clip copied out of the project still carries its recipe. Add **Remake exactly** and **Remake with a new seed**, and show the recipe under each take (replacing today's "Full prompts sent to Agnes", which shows what *would* be sent, not what was).

### 2. Gates on the timeline
Each shot gets a stage: *planned → still approved → prompt written → take approved*. Today's timeline colours (purple still, amber in progress, green take) become these stages, with an "approved" tick added. **Make all videos** only queues shots whose still is approved, so tries aren't wasted.

### 3. Continuity helpers
Includes the shared ffmpeg frame-extraction helper that steps 4 and 7 reuse.
- **Chain:** one click sets the next shot's start frame to this take's last frame (extracted with ffmpeg).
- **Character sheet:** generate a combined face/outfit/pose sheet once and use it as the cast reference.

### 4. Animatic before takes
A new **Animatic** button exports the cut from what exists now: the chosen take, else the chosen still held for the shot's length, else a slate card. Add an optional music track on the video. You type its tempo, or tap along to set it, and the timeline shows a bar grid; **Fit to bars** rounds shot lengths to whole bars within the 4–12 s limit. No beat detection, which would need audio packages. The animatic plays the music under the cut, and the final export can mix it in. It's built fast: stills become short clips with ffmpeg, so a 6-shot animatic takes seconds and uses no generation tries.

### 5. Providers
Split `agnes/` behind a small `VideoProvider` interface (`limits()`, `start()`, `status()`, `download()`). Add Qwen Cloud (Wan, Singapore free quota) and local ComfyUI (Wan 2.2 through its API) next to Agnes. Each provider declares its limits: reference tag form (`<Picture N>`, `@Image1`…), modes, seconds, sizes, how many pictures and sounds, whether it makes its own sound, and a prompt length cap. Write prompt and the mode menu read those limits instead of hard-coded Agnes rules.

| Provider | Cost | Catch |
|---|---|---|
| Agnes (today) | Free during the promotion | Queue often full; 720P; silent without a reference sound |
| Qwen Cloud (Wan) | Free quota for 90 days, Singapore only, then pay per use | Needs payment details to unlock; newest Wan models have no free quota |
| Local ComfyUI (Wan 2.2) | Free per video | Needs a strong NVIDIA card; minutes per clip; no sound; the user installs ComfyUI and the model |

Settings show which provider is in use and what it costs, so nothing paid runs by surprise.

### 6. A smarter queue
- **Make all approved videos:** queue every shot whose still is approved, one at a time as Agnes requires, and show the count and a rough finish time (about 10–20 min each on the free queue).
- **Off-peak start:** "start after 1 am" for an overnight run, since the queue is fullest in the UTC+8 afternoon and evening.
- **Pause and resume** the whole queue. Restarts already pick up videos Agnes accepted; queued-but-unsent shots should survive a restart too.
- **Keep today's backoff** (65 s after HTTP 429, 5 s while the queue is full).
- **Draft and final providers:** once step 5 exists, draft on the fastest or free provider and re-render approved takes on the best one. Until then this part waits.

### 7. Review pass
Two layers, both advice only; you decide.
- **Machine checks (no AI, always on):** with ffmpeg, flag a take that is shorter than asked, mostly black or frozen, silent when a sound was sent, or whose first frame doesn't match the start frame sent.
- **Look check (when a provider offers a vision model):** extract 3 frames and compare them to the approved still and the prompt. Flag drift in face or outfit, extra people, or text on screen.

First, test whether Agnes's text model accepts images. If it doesn't, ship the machine checks alone.

### 8. Agent interface
Add `python -m cli studio …` commands that talk to the running Studio's local API: list shots, set a shot's moment, write prompt, approve, queue takes, build the animatic, read recipes and review flags. Then extend the video-prompt skill into a **studio-director** skill that walks Claude through the gated process (plan → stills → approve → prompts → takes → review → cut). Output is JSON, so an agent can read it. No MCP server for now: it would need packages, and the CLI does the same job.

### 9. Templates
Ship 2–3 starter projects (product shot, short story, music clip) with bible, scenes and written prompts.

## Order

| # | Step | Size | Needs |
|---|---|---|---|
| 1 | Recipes | S | — |
| 2 | Gates | S | — |
| 3 | Continuity: frame-extraction helper, Chain, character sheet | S | — |
| 4 | Animatic and music | M | 3 (slates and held stills reuse the ffmpeg helper) |
| 5 | Providers | L | 1 (recipes record the provider) |
| 6 | Queue | M | 2 (only approved shots), 5 (draft vs final provider) |
| 7 | Review pass | M | 3 (frames), 5 (a provider with a vision model) |
| 8 | Agent interface | M | 1–6 stable, so the API doesn't churn under it |
| 9 | Templates | S | 2, 4 |

Steps 1–4 make the current Agnes-only tool clearly better within a few sessions. Step 5 is the big structural change, and it waits until those have proved the workflow.

## Risks
- Agnes's free promotion ending: providers (5) is the hedge.
- Vision review needs a model that takes images; Agnes's text model may not.
- Scope: each step should ship on its own, with tests against the fake server.
- Local ComfyUI can't be tested on a PC without a strong NVIDIA card; keep it behind the provider interface and test it with a fake ComfyUI server.

## Decisions (29 Dec 2026)
1. **Steps 1–4 first**, Agnes only.
2. **Second provider: local ComfyUI.**
3. **Music: yes**, a track per video with a bar grid.

### What this PC means for local ComfyUI
GTX 1660 Ti (6 GB, Turing), i7-9750H, 32 GB RAM, about 26 GB free on disk.
- **Use Wan 2.2 TI2V-5B, quantised (GGUF Q4/Q5), at 480p.** The 14B models don't fit 6 GB, even with offloading they would be impractically slow.
- **Expect tens of minutes per 5-second clip**, probably slower than Agnes's queue. Turing cards have no fast bf16/fp8 path, and SparkDiffusion's speed-up is Linux-only.
- **Disk is the first blocker.** ComfyUI, the 5B model, its text encoder and VAE need roughly 15–20 GB. Free up space first.
- **So local ComfyUI is a fallback**, for when Agnes is down or the promotion ends, and for overnight drafts. It is not a speed upgrade. Step 5 should still go ahead, but it isn't urgent while Agnes is free.
