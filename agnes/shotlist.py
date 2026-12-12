"""Reading the text model's shot list."""

import re

NUMBERING = re.compile(r"^\s*(\d+[.)]|[-*])\s+")


def parse_shot_reply(reply, count=None):
    """Split a reply into (outfit, [shot prompts]).

    The model is told to start with an "OUTFIT:" line and then give one prompt per line, but
    it sometimes adds numbering, bullets, headings or code fences. Those are dropped. If
    there are several OUTFIT lines the first one wins. The outfit is "" if there is none.
    """
    outfit, shots = "", []
    for line in (reply or "").splitlines():
        line = line.strip()
        stripped = line.lstrip("*# ").strip()
        if stripped.upper().startswith("OUTFIT:"):
            outfit = outfit or stripped.split(":", 1)[1].strip("* .")
            continue
        line = NUMBERING.sub("", line).strip()
        if line and not line.startswith(("```", "#")):
            shots.append(line)
    return outfit, shots[:count]
