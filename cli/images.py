"""Generate images with a free Agnes model from prompts stored in text files.

    python -m cli images input\\prompts\\sportswear.txt [more.txt ...]

Or drag one or more .txt files onto input\\generate_images.bat in File Explorer.

Each line of a text file is one prompt; blank lines and lines starting with #
are ignored. Images are saved in output/batch/<text file name>/, and running again
adds new images without overwriting old ones.

To keep the same person across images, pass a reference picture:

    python -m cli images --ref face.png input\\prompts\\sportswear.txt

Use --ref up to 3 times to give several references (a face, an outfit...). Agnes charges
for a 4th, so the tool refuses more.
"""

import argparse
import sys
import time
from pathlib import Path

from agnes import BATCH, PROJECT, Agnes, AgnesError, data_uri
from agnes.client import FREE_IMAGE_REFS

from .common import api_key, collect, say

PAUSE = 10  # seconds between requests, to stay inside free rate limits


def main():
    parser = argparse.ArgumentParser(prog="python -m cli images", description="Generate images from prompt text files.")
    parser.add_argument("files", nargs="+", type=Path, help="text files with one prompt per line")
    parser.add_argument("--ref", type=Path, action="append", default=[],
                        help=f"PNG or JPG to base every image on (up to {FREE_IMAGE_REFS}, the free limit; "
                             "say in the prompt what each is for)")
    args = parser.parse_args()

    if len(args.ref) > FREE_IMAGE_REFS:
        sys.exit(f"Use at most {FREE_IMAGE_REFS} --ref images: Agnes charges for the 4th and later.")
    try:
        references = [data_uri(path) for path in args.ref]
    except (OSError, AgnesError) as error:
        sys.exit(f"Can't read reference image: {error}")

    jobs, failed = collect(args.files)
    if not jobs:
        sys.exit("Nothing to generate.")

    agnes = Agnes(api_key(), notify=say)
    saved = 0
    for count, (stem, number, prompt) in enumerate(jobs, 1):
        if count > 1:
            time.sleep(PAUSE)
        print(f"[{count}/{len(jobs)}] {stem} #{number}: {prompt[:70]}", flush=True)
        try:
            url = agnes.image(prompt, references=references)
            path = agnes.download(url, "image", BATCH / stem, f"{stem}_{number:02d}")
        except AgnesError as error:
            say(f"FAILED: {error}")
            failed += 1
        else:
            saved += 1
            say(f"saved {path.relative_to(PROJECT)}")
    print(f"Done: {saved}/{len(jobs)} images saved under {BATCH}")
    sys.exit(1 if failed else 0)
