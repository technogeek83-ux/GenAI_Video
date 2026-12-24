"""Ask the Agnes text model to turn a shot script into image prompts.

    python -m cli prompts input\\briefs\\petals.md

Saves one prompt per shot to input/prompts/<script name>_shots.txt, ready to use with
python -m cli images. An existing file is never overwritten.
"""

import argparse
import sys
import time
from pathlib import Path

from agnes import MODEL, PROMPTS, Agnes, AgnesError, parse_shot_reply

from .common import api_key, say

INSTRUCTIONS = """You are a professional photographer and prompt writer.
Turn the shot script into one image generation prompt per shot, in order.

Rules:
- The first line of your reply must start with "OUTFIT:" and describe one exact clothing
  design in detail: garment type, colour, fabric, neckline, sleeves, waist, length and
  details. Where the script leaves these open, choose them yourself.
- After that line, output only the prompts, one per line. No numbering, headings, blank
  lines or commentary.
- Each prompt is a single paragraph describing one still frame.
- Each image is generated on its own, so every prompt must repeat the full description of
  the character (including that she is an adult and her age), clothing, setting and light,
  using the same wording each time.
- Negative (must never happen): clothes not the same design between shots. Do not describe
  the clothing differently in any prompt from the OUTFIT line.
- Include the action, expression, camera framing and lens.
- End each prompt with: natural skin texture, photorealistic"""


def main():
    parser = argparse.ArgumentParser(prog="python -m cli prompts", description="Generate image prompts from a shot script.")
    parser.add_argument("script", type=Path, help="text or Markdown file describing the shots")
    args = parser.parse_args()

    try:
        script = args.script.read_text(encoding="utf-8-sig")
    except OSError as error:
        sys.exit(f"FAIL: {error}")
    try:
        reply = Agnes(api_key(), notify=say).chat(INSTRUCTIONS, script)
    except AgnesError as error:
        sys.exit(f"FAIL: {error}")

    # Add the outfit to every prompt here, so it is guaranteed to be word for word the same.
    outfit, shots = parse_shot_reply(reply)
    if not outfit or not shots:
        sys.exit("FAIL: the model did not return one OUTFIT line and the prompts. Please run it again.")
    prompts = [f"{shot.rstrip('. ')}. Exact outfit, same design in every shot: {outfit}." for shot in shots]

    PROMPTS.mkdir(parents=True, exist_ok=True)
    path = PROMPTS / f"{args.script.stem}_shots.txt"
    if path.exists():
        path = PROMPTS / f"{args.script.stem}_shots_{time.strftime('%Y%m%d-%H%M%S')}.txt"
    header = f"# Written by {MODEL} from {args.script.name}. One prompt per line.\n"
    path.write_text(header + "\n".join(prompts) + "\n", encoding="utf-8")
    print(f"Saved {len(prompts)} prompts to {path}")
