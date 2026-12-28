---
name: video-prompt
description: Use when writing, rewriting or reviewing a prompt for an AI video model (Veo, Sora, Runway, Kling, Wan, Seedance, Muse or the AgnesAI Studio's video provider), including turning a shot idea, reference pictures, start/end frames or sounds into a video prompt.
---

# Video prompt

Write video prompts as a brief for a camera crew that has never seen the storyboard: one shot, concrete details, a clear job for every reference. The full reasoning and sources are in `docs/video-prompt-guide.md`; read it when a case isn't covered here.

## Agnes free tier (the default target)

Unless the user names another model, write for `agnes-video-2.5-flash` on Agnes's free tier. Details in the guide's "Agnes free tier" section.
- **Tags:** `<Picture 1>`…`<Picture 5>` and `<Audio 1>`…`<Audio 3>`, in upload order. Never `@Image1` for Agnes.
- **One mode per shot:** text, keyframe (start and/or end frame) or reference (pictures and/or sounds). Never combine frames with reference pictures or sounds. If the user wants both, suggest making a still from up to 3 reference pictures first, then using it as the start frame.
- **4–12 seconds, 720P only.** Ratios: 16:9, 9:16, 4:3, 3:4, 1:1, 21:9. In keyframe mode the picture sets the shape.
- **Sound only through `<Audio N>`.** With no reference sound the clip is silent, so skip the Sound section and tell the user.
- **Stills:** at most 3 reference pictures, because the 4th and later cost money.
- **Each try can take 6–11 minutes in the queue**, so run the checklist before handing the prompt over.

## Inputs to gather first

From the user or the Studio shot card:
- The shot idea (what happens, the mood).
- Reference pictures, in order, and what each is for. If a picture's job is unclear, ask; don't guess.
- Start frame and end frame, if any.
- Sounds wanted, and whether music or dialogue is allowed.
- Target model, duration, aspect ratio, resolution and seed. These go in the API settings, not only in the text.

## Pick the template

**No start image** (text-to-video, or reference pictures only). Use the full template, most important first:

```
Format:     [duration], [ratio], one continuous shot, no cuts.
Camera:     Start [framing + position]. [One main move], ending on [final view].
Subject:    [Who/what], [face] from <Picture 1>, [outfit, build] from <Picture 2>.
Action:     [1–2 concrete beats, in order, each with an end point].
Scene:      [Place] from <Picture N>. [The 2–3 details that carry the shot].
Look:       [Lighting source + colour], [lens / depth of field], [3–5 colours], [film style].
Sound:      <Audio 1> as [its job]. No dialogue. No music.   (Agnes: only with a reference sound)
Keep clean: [What the frame stays free of, e.g. no on-screen text].
```

**With a start image** (image-to-video, or start + end frames). The picture already sets the subject, scene and look, so describe only what changes:

```
Camera:     [One main move, from the start frame to the end frame].
Action:     [What moves, and how it ends].
Sound:      [...]   (not on Agnes: keyframe mode takes no sounds, so the clip is silent)
```

Drop any section that doesn't apply. Use a short prompt to explore ideas and the full template once the shot is decided.

## Rules

1. **One shot, one main camera move**, with a start, a path and an end. Use camera words: dolly push-in, tracking shot, crane up, slow pan, arc, over-the-shoulder, POV, fixed camera.
2. **Tie the move to the subject** ("pushes in on her face as she turns"), not "cinematic camera movement".
3. **Concrete motion:** "jogs three steps and stops at the curb", not "moves quickly". One or two actions, each with an end point.
4. **Every reference gets a job:** face, outfit/body, location, prop, style, or for `<Audio N>` which sound it is. A bare tag is the most common failure. Number them in upload order. Use the target model's tag form (Agnes `<Picture N>`, Seedance `@Image1`).
5. **Don't redescribe a start image.** Write motion and camera instead.
6. **Start + end frames:** describe the move that joins them.
7. **Sound:** on Agnes, sound comes only from `<Audio N>` in reference mode. On models that generate sound, put dialogue in quotes and use `SFX:` and `Ambient:` prefixes. Write "No music" and "No dialogue" explicitly when meant.
8. **Phrase exclusions positively** ("a deserted road with no cars"). Use the model's negative-prompt field when it has one.
9. **Repeat key looks in words** too ("short black hair, red jacket"). For consistency across shots, reuse the exact same reference pictures and chain the last frame of one clip into the next.
10. **Stay under the model's length limit:** about 800 characters for Wan 2.2 (it cuts silently), 1,000 for Runway, 2,500 for Kling.

## Output

Give the user:
1. The prompt, in a code block, ready to paste.
2. The mode and the settings that belong outside the prompt (duration, ratio, seed, which picture is the start or end frame, which files are `<Picture N>` and `<Audio N>`).
3. One line on any reference picture whose job you assumed.

Before handing it over, check: one mode only, 4–12 s, one move with an end, every tag has a job, no redescribing a start image, sound says what's absent, under the length limit.
