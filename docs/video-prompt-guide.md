# Video prompt guide

How to write prompts for AI video models, merged from the official guides of Google Veo 3.1, OpenAI Sora 2, Runway Gen-4, Kling, Alibaba Wan and ByteDance Seedance 2.0. Where the guides disagree, this follows the majority and notes the exception.

## The idea in one line

Brief the model like a camera crew that has never seen your storyboard: one shot, concrete details, and a clear job for every reference.

## Agnes free tier: what changes

AgnesAI's video model, `agnes-video-2.5-flash`, is free during Agnes's promotion. It sets these limits, from [agnes/client.py](../agnes/client.py), [studio/store.py](../studio/store.py) and the live tests in [agnes-api-notes.md](agnes-api-notes.md):

| | Free tier |
|---|---|
| Resolution | 720P only (1280×720 at 16:9) |
| Length | 4–12 seconds. A 5 s request came back 4.48 s, so leave the action a little slack |
| Aspect ratio | 16:9, 9:16, 4:3, 3:4, 1:1, 21:9. With start/end frames, the video takes the picture's shape instead |
| Reference tags | `<Picture 1>`…`<Picture 5>` and `<Audio 1>`…`<Audio 3>`, numbered in upload order. Not `@Image1` |
| Reference pictures | Up to 5 for a video. Stills: up to 3 free (the 4th and later cost money, so Studio never sends them) |
| Reference sounds | Up to 3 (mp3, wav, m4a) |
| Modes | One per shot: **text**, **keyframe** (start and/or end frame) or **reference** (pictures and/or sounds). Frames and references can't be mixed |
| Sound | In testing, a video with no reference sound came back silent. Assume the Sound section does nothing unless you attach `<Audio N>` |
| Seed | 0 to 2,147,483,647 |
| Speed | The free queue is often full (HTTP 503), worst in the UTC+8 afternoon and evening. Getting a clip accepted took 6–11 minutes in testing |

**What that means for prompts:**
- **Each try is slow, so get the prompt right before sending.** Run the checklist. Explore with stills first: they're quicker and work as start frames later.
- **Pick the mode first, because it decides the template.** Keyframe → the short template. Reference → the full template with `<Picture N>` roles. Text → the full template with no tags.
- **For a character who must match, and a set camera path, choose one.** Keyframe mode holds the path and the look of the start picture. Reference mode holds identity across shots. To get both, make a still with the character references first (up to 3 free), then use it as the start frame.
- **Sound comes from `<Audio N>`.** Give each sound a job, like the pictures: "<Audio 1> as the ambient wind under the whole shot". Without one, write no Sound section; the clip will be silent anyway.
- **Chain shots through frames.** Save the last frame of one clip and use it as the next clip's start frame.

## The template

Write the sections in this order. Put what matters most first: in community testing, models follow the first few instructions reliably and start dropping later ones.

```
Format:     10 s, 16:9, one continuous shot, no cuts.
Camera:     Start [framing + position]. [One main move], ending on [final view].
Subject:    [Who/what], from <Picture 1> (face) and <Picture 2> (outfit, build).
Action:     [1–2 concrete beats, in order].
Scene:      [Place], from <Picture 3>. [The 2–3 details that matter].
Look:       [Lighting], [lens/depth of field], [3–5 colours], [film style].
Sound:      Ambient: [...]. SFX: [...]. Dialogue: [...] / no dialogue. Music: [...] / no music.
Keep clean: [What the frame must stay free of, e.g. "clean frame, no on-screen text"].
```

**With a start image**, the picture already sets subject, scene and look. Cut the prompt down to what changes:

```
Camera:     [One main move, start → end].
Action:     [What moves, and how it ends].
Sound:      [...]
```

Leave out any section that doesn't apply. **Short or full?** The guides disagree. Sora's finds short prompts often more surprising and better; the others push for structure. Use short prompts to explore ideas and the full template once you know the shot you want.

## Section by section

### Format
- Put duration, aspect ratio and resolution in the API settings when the model has them. Writing "make it longer" in the prompt does nothing (Sora).
- Say **"one continuous shot, no cuts"** for a single take. Otherwise some models cut.
- Think of each clip as one scene. 5–10 seconds holds one or two actions; build a sequence from several clips (Runway, Kling).

### Camera
- Use real camera words: *dolly push-in*, *tracking shot*, *crane up*, *slow pan*, *arc shot*, *over-the-shoulder*, *POV*, *fixed camera* (for no movement).
- **One main move per shot.** Give it a start, a path and an end: "Start on a close-up, then pull back to reveal the whole room" (Kling).
- Tie the move to the subject: "the camera pushes in on her face as she turns to the window" beats "cinematic camera movement" (Kling).
- If you name no move, the model picks one (Wan).

### Subject and action
- Be concrete about how things move: "jogs three steps and stops at the curb", not "moves quickly" (Sora).
- One or two actions per clip, in the order they happen.
- Give motion an end point ("…then settles back into place"). Open-ended motion tends to drift or warp near the end.
- Image-to-video: the picture already sets the look, so the prompt should be **mostly motion and camera**. Don't redescribe the picture (Runway, Wan, Kling).

### Scene
- Pick the 2–3 details that carry the shot. "Wet asphalt, zebra crossing, neon reflection" beats "a beautiful street" (Sora).

### Look
- Lighting source and colour temperature ("warm desk lamp, cold blue light from the window"), lens and depth of field, a film style, and 3–5 main colours.

### Sound (for models with audio)
- **Dialogue** in quotation marks: *A woman says, "We have to leave now."* Keep lines short. With several speakers, label each the same way every time (Veo, Sora).
- **SFX:** and **Ambient:** as prefixes: *SFX: thunder cracks in the distance.* (Veo)
- Say "no music" and "no dialogue" when you mean it, or the model may add them.

### Keep clean
- Most models do better with what *should* be there than with a list of "no"s (Runway, Veo). Write "a deserted landscape with no buildings" rather than "no buildings". Use the model's negative-prompt field when it has one (Wan, Kling).

## Reference images

### Give every reference one job
A bare `<Picture 1>` (Seedance: `@Image1`) with no role is the most common failure (Seedance). Say what each image is for:

| Role | Example wording |
|---|---|
| Face / identity | the man's face from <Picture 1> |
| Outfit / body | his clothes and build from <Picture 2> |
| Location | the study from <Picture 3> |
| Prop | the crystal ball on the desk from <Picture 4> |
| Style | match the colour and grain of <Picture 5> |
| Sound | <Audio 1> as the ambient wind under the whole shot |

- Number references in upload order. Agnes numbers pictures and sounds separately (`<Picture 1>`, `<Audio 1>`). Other models use their own tags, such as Seedance's `@Image1`.
- On Agnes, start and end frames aren't tagged references. They're a separate mode (see above).
- Attach logos and exact objects as images instead of describing them.
- Still describe the key look in words ("short black hair, red jacket"). Image and text together hold better than either alone.
- If a face keeps drifting, put the face, outfit and pose into **one combined reference sheet** and use that instead (Seedance).

### Start and end frames
- The start image is the first frame; the end image is the last. Describe the **move that joins them**: "A smooth 180° arc from the front of the singer to a POV from behind her" (Veo).
- Make both frames with the same image tool in one session so they match: same lighting, same character (Veo).
- Runway Gen-4 always needs a start image.

### Keeping a character the same across shots
- Reuse the **exact same** reference images in every shot.
- Chain clips: the last frame of one becomes the first frame of the next (Seedance).
- Keep the seed fixed while you change one thing at a time. This isn't from the guides, but it works on any model that takes a seed.

## Multi-shot in one clip
Some models (Veo 3.1) take timed segments:

```
[00:00-00:02] Medium shot from behind the explorer...
[00:02-00:04] Reverse shot of her face. SFX: rustling leaves.
[00:04-00:06] Wide crane shot revealing the temple.
```

For other models, generate one shot per clip and cut them together.

## How to iterate
1. Start with the essential motion only. Once that works, add camera, then look, then sound (Runway).
2. When a result is close, keep it (same seed or as a reference) and change **one thing** (Sora).
3. Draft on the cheap or fast model, then render the keeper on the best one (Runway: draft on Turbo).
4. Let an LLM expand a short idea into this template. Then trim (Veo, Sora).

## Before you generate
- [ ] One shot, one main camera move, with a start and an end
- [ ] One or two actions, each with an end point
- [ ] Every `<Picture N>` and `<Audio N>` has a job
- [ ] Agnes: one mode only (text, keyframe or reference), 4–12 s
- [ ] Image-to-video: no redescribing the picture
- [ ] Sound says what's there *and* "no music / no dialogue" if meant
- [ ] Duration, ratio and resolution set in the settings, not only the text
- [ ] Under the model's length limit

## Model notes

Prompt-length limits come from third-party testing, not the official guides. Check your provider's API docs.

| Model | Prompt length | Notes |
|---|---|---|
| Veo 3.1 | — | 4/6/8 s, 720p/1080p. Audio, reference images, first/last frame, timestamps. |
| Sora 2 | — | Settings go in the API. Dialogue in its own block. |
| Runway Gen-4 / 4.5 | 1,000 chars | Gen-4 needs a start image; 4.5 also does text-to-video. Describe motion, not what to avoid. |
| Kling | 2,500 chars + 2,500 negative | Formula: subject + motion + scene + camera + light + mood. |
| Wan 2.2 (Alibaba) | 800 chars + 500 negative, cut silently | Image-to-video: motion + camera only. Newer Wan models take a sound section. |
| Seedance 2.0 | — | Up to 9 images, 3 videos, 3 audio. @tag roles. |

## Example

The prompt from the "Muse Video 2" tutorial, rewritten for Agnes. It uses reference mode (5 pictures, 1 sound), so it can't also have a start frame. The original's chair creak and breathing would need their own sound files, as `<Audio 2>` and `<Audio 3>`:

```
Format:     10 s, 16:9, one continuous shot, no cuts.
Camera:     Start at a front three-quarter angle on the desk. Arc slowly behind the
            man, over his shoulder, and push into the crystal ball, ending on the
            town inside.
Subject:    A man, face from <Picture 1>, clothes and build from <Picture 2>.
Action:     He leans slowly toward the crystal ball and keeps looking at it.
Scene:      The study from <Picture 3>. Large dark-blue wooden window on the left wall,
            snow falling outside. Crystal ball on the desk from <Picture 4>; inside it,
            the town from <Picture 5> at night in snow, one window lit yellow.
Look:       Live-action, cinematic. Late night, warm yellow desk lamp, cold blue
            snow light from the window, shallow depth of field.
Sound:      <Audio 1> as faint wind under the whole shot. No dialogue. No music.
Keep clean: Clean frame, no subtitles or on-screen text.
```

## Sources
- Google Cloud, *Ultimate prompting guide for Veo 3.1* — https://cloud.google.com/blog/products/ai-machine-learning/ultimate-prompting-guide-for-veo-3-1
- Google DeepMind, *Veo prompt guide* — https://deepmind.google/models/veo/prompt-guide/
- OpenAI Cookbook, *Sora 2: Prompting Guide* — https://developers.openai.com/cookbook/examples/sora/sora2_prompting_guide
- Runway, *Gen-4 Video Prompting Guide* — https://help.runwayml.com/hc/en-us/articles/39789879462419-Gen-4-Video-Prompting-Guide
- Kling, *Prompt guide* and *Camera control guide* — https://kling.ai/blog/kling-ai-prompt-guide, https://kling.ai/blog/kling-ai-camera-control-video-guide
- Alibaba Cloud Model Studio, *Video generation prompt guide* — https://www.alibabacloud.com/help/en/model-studio/text-to-video-prompt
- BytePlus ModelArk, *Seedance 2.0 prompt guide* — https://docs.byteplus.com/en/docs/modelark/seedance-2-0-prompt-guide
