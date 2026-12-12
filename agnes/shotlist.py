"""Reading the text model's shot lists."""

import re

NUMBERING = re.compile(r"^\s*(\d+[.)]|[-*])\s+")
SCENE_LABEL = re.compile(r"^scene\s*\d*\s*[:.\-]\s*", re.IGNORECASE)
SHOT_LABEL = re.compile(r"^shot\s*\d*\s*[:.\-]\s*", re.IGNORECASE)


def _outfit(line):
    """The outfit text if this is an OUTFIT line, else None."""
    stripped = line.strip().lstrip("*# ").strip()
    if stripped.upper().startswith("OUTFIT:"):
        return stripped.split(":", 1)[1].strip("* .")
    return None


def parse_shot_reply(reply, count=None):
    """Split a reply into (outfit, [shot prompts]).

    The model is told to start with an "OUTFIT:" line and then give one prompt per line, but
    it sometimes adds numbering, bullets, headings or code fences. Those are dropped. If
    there are several OUTFIT lines the first one wins. The outfit is "" if there is none.
    """
    outfit, shots = "", []
    for line in (reply or "").splitlines():
        found = _outfit(line)
        if found is not None:
            outfit = outfit or found
            continue
        line = NUMBERING.sub("", line.strip()).strip()
        if line and not line.startswith(("```", "#")):
            shots.append(line)
    return outfit, shots[:count]


def parse_breakdown(reply):
    """Split a scene breakdown into (outfit, scenes).

    Expected shape, though the model may number, bold or bullet any line:

        OUTFIT: one exact clothing design
        SCENE: heading | setting and light
        framing | camera movement | what happens
        ...

    Each scene is {"heading", "setting", "shots": [{"framing", "movement", "prompt"}]}. The
    camera parts are the model's own words; the caller maps them to its vocabulary. A shot
    line without "|" is all prompt. Shots before the first SCENE line get a scene with an
    empty heading, so a reply that forgets scenes still yields its shots.
    """
    outfit, scenes = "", []
    for raw in (reply or "").splitlines():
        found = _outfit(raw)
        if found is not None:
            outfit = outfit or found
            continue
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        heading = line.startswith("#")
        line = NUMBERING.sub("", line.lstrip("#").strip()).strip()
        line = line.replace("**", "").strip()
        if SCENE_LABEL.match(line):
            title, _, setting = SCENE_LABEL.sub("", line, count=1).partition("|")
            scenes.append({"heading": title.strip(" *."), "setting": setting.strip(" *"), "shots": []})
            continue
        if heading or not line or line.endswith(":"):
            continue  # other headings and lead-ins ("Here is your film:") are commentary
        line = SHOT_LABEL.sub("", line, count=1)
        parts = [part.strip() for part in line.split("|")]
        if len(parts) >= 3:
            shot = {"framing": parts[0], "movement": parts[1], "prompt": " | ".join(parts[2:])}
        elif len(parts) == 2:
            shot = {"framing": parts[0], "movement": "", "prompt": parts[1]}
        else:
            shot = {"framing": "", "movement": "", "prompt": line}
        if not shot["prompt"]:
            continue
        if not scenes:
            scenes.append({"heading": "", "setting": "", "shots": []})
        scenes[-1]["shots"].append(shot)
    return outfit, [scene for scene in scenes if scene["shots"]]
