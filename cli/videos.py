"""Generate videos with the free Agnes video model from prompts in text files.

    python -m cli videos input\\prompts\\petals_video.txt [more.txt ...]

Or drag one or more .txt files onto input\\generate_videos.bat in File Explorer.

Each line of a text file is one prompt (blank lines and lines starting with #
are ignored). Videos are made one at a time, because the free tier allows very
few video requests, and saved in output/batch/<text file name>/.

Generating takes roughly 6-10 minutes per video. If Agnes says its video queue is
full, the script keeps retrying for --wait minutes before giving up on a prompt.
Use --dry-run to see exactly what would be sent, without sending anything.

Every video in a run can start or end on a picture, or use reference pictures and sounds:
    --first a.png          start on this picture       --last b.png   end on this picture
    --image face.png       a reference picture (up to 5; say <Picture 1>, <Picture 2>... in the prompt)
    --audio tone.mp3       a reference sound (up to 3; say <Audio 1>... in the prompt)
    --seed 7               the same seed makes a similar video again
Each is a PNG/JPG (pictures) or MP3/WAV/M4A (sounds) on this computer, or a link. A video starts or
ends on a picture, or uses references, not both. Everything is free.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from agnes import BATCH, HOST, PROJECT, Agnes, AgnesError, data_uri
from agnes.client import AUDIO_TYPES, IMAGE_SUFFIXES, MAX_SEED

from .common import api_key, collect, say

RATIOS = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]


def seed(text):
    try:
        value = int(text)
    except ValueError:
        value = -1
    if not 0 <= value <= MAX_SEED:
        raise argparse.ArgumentTypeError(f"a whole number from 0 to {MAX_SEED}")
    return value


def media(value, sound=False):
    """A link stays a link; a file on this computer is sent as data."""
    if value.startswith(("http://", "https://")):
        return value
    path = Path(value)
    if sound and path.suffix.lower() not in AUDIO_TYPES:
        raise AgnesError(f"{value}: a sound must be an MP3, WAV or M4A file")
    if not sound and path.suffix.lower() not in IMAGE_SUFFIXES:
        raise AgnesError(f"{value}: a picture must be a PNG or JPG file")
    try:
        return data_uri(path)
    except OSError as error:
        raise AgnesError(f"{value}: {error.strerror or error}") from None


def video_inputs(args):
    """The pictures, sounds and seed for every video, checked before anything is sent."""
    inputs = {
        "first_frame": media(args.first) if args.first else None,
        "last_frame": media(args.last) if args.last else None,
        "images": [media(item) for item in args.image],
        "audios": [media(item, sound=True) for item in args.audio],
        "seed": args.seed,
    }
    Agnes.video_payload("", args.seconds, args.ratio, **inputs)  # raises if the mix is not allowed
    return inputs


def readable(payload):
    """The payload with data shortened to its type and size, for printing."""
    def short(value):
        match = re.match(r"(data:[^;]+;base64,)(.*)", value) if isinstance(value, str) else None
        return f"{match.group(1)}... ({len(match.group(2)) * 3 // 4 // 1024 + 1} KB)" if match else value
    return {key: [short(v) for v in value] if isinstance(value, list) else short(value)
            for key, value in payload.items()}


def main():
    parser = argparse.ArgumentParser(prog="python -m cli videos", description="Generate videos from prompt text files.")
    parser.add_argument("files", nargs="+", type=Path, help="text files with one prompt per line")
    parser.add_argument("--seconds", type=int, choices=range(4, 13), default=5, metavar="4-12",
                        help="length of each video (default 5)")
    parser.add_argument("--ratio", choices=RATIOS, default="16:9", help="aspect ratio (default 16:9)")
    parser.add_argument("--wait", type=int, default=60, metavar="MINUTES",
                        help="how long to keep retrying while Agnes's video queue is full (default 60)")
    parser.add_argument("--retry", type=int, default=65, metavar="SECONDS",
                        help="seconds between attempts while the queue is full (default 65)")
    parser.add_argument("--first", metavar="PICTURE", help="start every video on this picture")
    parser.add_argument("--last", metavar="PICTURE", help="end every video on this picture")
    parser.add_argument("--image", action="append", default=[], metavar="PICTURE",
                        help="a reference picture, up to 5 (<Picture 1>... in the prompt)")
    parser.add_argument("--audio", action="append", default=[], metavar="SOUND",
                        help="a reference sound, up to 3 (<Audio 1>... in the prompt)")
    parser.add_argument("--seed", type=seed, metavar="NUMBER", help="repeat a look with the same seed")
    parser.add_argument("--dry-run", action="store_true", help="show what would be sent, send nothing")
    args = parser.parse_args()
    try:
        inputs = video_inputs(args)
    except AgnesError as error:
        sys.exit(f"FAIL: {error}")
    if inputs["first_frame"] or inputs["last_frame"]:
        print("Note: --ratio is not sent; the video takes the shape of the first or last picture.")

    jobs, failed = collect(args.files)
    if not jobs:
        sys.exit("Nothing to generate.")

    if args.dry_run:
        for stem, number, prompt in jobs:
            print(f"{stem} #{number}: POST {HOST}/v1/videos")
            payload = Agnes.video_payload(prompt, args.seconds, args.ratio, **inputs)
            print(json.dumps(readable(payload), indent=2, ensure_ascii=False))
        print(f"Dry run: {len(jobs)} video(s), nothing sent.")
        sys.exit(1 if failed else 0)

    agnes = Agnes(api_key(), notify=say, queue_wait=args.retry)
    saved = 0
    try:
        for count, (stem, number, prompt) in enumerate(jobs, 1):
            print(f"[{count}/{len(jobs)}] {stem} #{number}: {prompt[:70]}", flush=True)
            try:
                video_id = agnes.start_video(prompt, seconds=args.seconds, ratio=args.ratio,
                                             wait_minutes=args.wait, **inputs)
                say(f"accepted, video_id {video_id}. Usually takes 6-10 minutes.")
                url = agnes.await_video(video_id)
                path = agnes.download(url, "video", BATCH / stem, f"{stem}_{number:02d}")
            except AgnesError as error:
                say(f"FAILED: {error}")
                failed += 1
            else:
                saved += 1
                say(f"saved {path.relative_to(PROJECT)} ({path.stat().st_size // 1024} KB)")
    except KeyboardInterrupt:
        print("\nStopped. A video that was already accepted may still finish on Agnes's side.")
        sys.exit(130)
    print(f"Done: {saved}/{len(jobs)} videos saved under {BATCH}")
    sys.exit(1 if failed else 0)
