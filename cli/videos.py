"""Generate videos with the free Agnes video model from prompts in text files.

    python batch_videos.py input\\prompts\\petals_video.txt [more.txt ...]

Or drag one or more .txt files onto input\\generate_videos.bat in File Explorer.

Each line of a text file is one prompt (blank lines and lines starting with #
are ignored). Videos are made one at a time, because the free tier allows very
few video requests, and saved in output/batch/<text file name>/.

Generating takes roughly 6-10 minutes per video. If Agnes says its video queue is
full, the script keeps retrying for --wait minutes before giving up on a prompt.
Use --dry-run to see exactly what would be sent, without sending anything.
"""

import argparse
import json
import sys
from pathlib import Path

from agnes import BATCH, HOST, PROJECT, Agnes, AgnesError

from .common import api_key, collect, say

RATIOS = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]


def main():
    parser = argparse.ArgumentParser(description="Generate videos from prompt text files.")
    parser.add_argument("files", nargs="+", type=Path, help="text files with one prompt per line")
    parser.add_argument("--seconds", type=int, choices=range(4, 13), default=5, metavar="4-12",
                        help="length of each video (default 5)")
    parser.add_argument("--ratio", choices=RATIOS, default="16:9", help="aspect ratio (default 16:9)")
    parser.add_argument("--wait", type=int, default=60, metavar="MINUTES",
                        help="how long to keep retrying while Agnes's video queue is full (default 60)")
    parser.add_argument("--retry", type=int, default=65, metavar="SECONDS",
                        help="seconds between attempts while the queue is full (default 65)")
    parser.add_argument("--dry-run", action="store_true", help="show what would be sent, send nothing")
    args = parser.parse_args()

    jobs, failed = collect(args.files)
    if not jobs:
        sys.exit("Nothing to generate.")

    if args.dry_run:
        for stem, number, prompt in jobs:
            print(f"{stem} #{number}: POST {HOST}/v1/videos")
            print(json.dumps(Agnes.video_payload(prompt, args.seconds, args.ratio), indent=2, ensure_ascii=False))
        print(f"Dry run: {len(jobs)} video(s), nothing sent.")
        sys.exit(1 if failed else 0)

    agnes = Agnes(api_key(), notify=say, queue_wait=args.retry)
    saved = 0
    try:
        for count, (stem, number, prompt) in enumerate(jobs, 1):
            print(f"[{count}/{len(jobs)}] {stem} #{number}: {prompt[:70]}", flush=True)
            try:
                video_id = agnes.start_video(prompt, seconds=args.seconds, ratio=args.ratio,
                                             wait_minutes=args.wait)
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
