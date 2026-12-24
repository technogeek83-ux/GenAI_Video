# Phase 1: Agnes client — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The client can send every video mode Agnes Flash offers, never sends a paid image request, and survives 429s and not-yet-ready downloads.

**Architecture:** All changes are in `agnes/client.py`, behind the existing `Agnes` class. Two callers change only so they keep working: the studio's still references are capped at 3, and the CLI refuses more than 3 `--ref`.

**Tech Stack:** Python 3.9+ standard library, `unittest`, the fake server in `test/test_client.py`.

**Spec:** `docs/superpowers/specs/2026-12-23-all-generation-modes-design.md` (Phase 0 results, Phase 1)

## Global Constraints

- Free only: at most 3 image references (`FREE_IMAGE_REFS = 3`), with no override.
- Video limits: `MAX_VIDEO_IMAGES = 5`, `MAX_VIDEO_AUDIOS = 3`; `seconds` is a string; size is `"720P"`.
- Keyframe sends no `aspect_ratio`; frames and references never mix; text sends neither.
- No live calls in tests. Standard library only.

## Review Focus

- A caller passes `last_frame` only → keyframe mode with no `first_frame` key (test in Task 1).
- `audios` without `images` → reference mode with no `images` key (Task 1).
- `seed=0` is a real seed and must be sent (Task 1).
- A 4-reference still request raises before any HTTP call (Task 2: the fake server records no POST).
- A "NoSuchKey" page that never turns into a video still fails, with a clear message, after the retries (Task 3).

---

### Task 1: Video payload — end frame, audio, seed

**Files:** Modify `agnes/client.py` (constants, `data_uri`, `video_payload`, `start_video`). Test: `test/test_client.py`.

**Interfaces — Produces:**
- `Agnes.video_payload(prompt, seconds, ratio, first_frame=None, images=(), *, last_frame=None, audios=(), seed=None) -> dict`
- `Agnes.start_video(prompt, *, seconds, ratio, first_frame=None, last_frame=None, images=(), audios=(), seed=None, wait_minutes=60) -> str`
- `MAX_VIDEO_AUDIOS = 3`; `data_uri(path)` accepts `.png .jpg .jpeg .mp3 .wav .m4a`.

- [ ] Tests: `test_last_frame_only_is_keyframe` (mode keyframe, `last_frame` set, no `first_frame`, no `aspect_ratio`); `test_first_and_last_frame` (both keys); `test_audio_only_is_reference` (`audios` set, no `images`, has `aspect_ratio`); `test_images_and_audios_together`; `test_more_than_three_audios_is_refused`; `test_frames_and_references_never_mix` (last_frame + audios raises); `test_seed_is_sent_and_zero_counts` (`seed=0` → `"seed": 0`; None → no key); `test_data_uri_types` (`.mp3`→`audio/mpeg`, `.wav`→`audio/wav`, `.m4a`→`audio/mp4`, png/jpeg by bytes); `test_keyframe_status_check_names_the_model` (poll query has `model_name=agnes-video-2.5-flash`).
- [ ] Run `python test\test_client.py -v` → the new tests fail.
- [ ] Implement. Error messages are user sentences, `kind="reply"`.
- [ ] Run → all pass. Commit.

### Task 2: Free-only image references

**Files:** `agnes/client.py` (`image`, `FREE_IMAGE_REFS`), `studio/store.py` (`shot_references(project, scene, limit=MAX_REFERENCES)`), `studio/app.py` (still job passes `limit=FREE_IMAGE_REFS`), `cli/images.py` (refuses more than 3 `--ref`). Tests: `test/test_client.py`, `test/test_studio.py`.

- [ ] Tests: `test_image_refuses_more_than_three_references` (raises, and the fake server saw no POST); `test_a_still_sends_at_most_three_references` (studio: project with 4 cast refs → the fake's image request has 3 and the job says one was left out).
- [ ] Run → fail. Implement. Run → pass. Commit.

### Task 3: Busy and not-ready retries

**Files:** `agnes/client.py` (`__init__` gains `busy_wait=65`, `ready_tries=10`, `ready_wait=30`; `start_video`; `download`). Test: `test/test_client.py` (the fake gains `create_replies` code 429 and a `download_bodies` list).

- [ ] Tests: `test_429_waits_busy_wait_and_503_waits_queue_wait` (record the sleeps: `[65, 5]` with `queue_wait=5`); `test_download_waits_for_a_not_ready_video` (NoSuchKey XML, then the MP4 → saved, one `ready_wait` sleep); `test_download_gives_up_after_ready_tries` (always NoSuchKey → AgnesError that says the video is not ready, after `ready_tries` attempts).
- [ ] Run → fail. Implement: in `download`, a video body under 1024 bytes containing `NoSuchKey` sleeps `ready_wait` and tries again, up to `ready_tries` times. Other bad bodies fail at once, as today.
- [ ] Run → pass.
- [ ] Run every offline test suite: `python test\test_client.py`, `python test\test_studio.py`, `python test\test_layout.py`. Commit.
