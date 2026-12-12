"""Joining a project's clips into one movie with ffmpeg."""

import shutil
import subprocess
import time
from pathlib import Path

from .errors import Invalid, JobError


def concat_line(path):
    """One line of an ffmpeg concat list. A single quote inside the path is written as '\\''."""
    return "file '" + Path(path).as_posix().replace("'", "'\\''") + "'"


def check_available():
    if not shutil.which("ffmpeg"):
        raise Invalid("Exporting needs ffmpeg, which was not found on this computer.")


def join_clips(job, clips, folder, stem="movie"):
    """Write folder/<stem>-<time>.mp4 from the clips and return its path."""
    folder.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    listing, target = folder / f"clips-{stamp}.txt", folder / f"{stem}-{stamp}.mp4"
    listing.write_text("".join(concat_line(clip) + "\n" for clip in clips), encoding="utf-8")
    job.say(f"Joining {len(clips)} clips")
    base = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing)]
    for options in (["-c", "copy"], ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]):
        job.check()
        try:
            done = subprocess.run(base + options + [str(target)], capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise JobError(f"ffmpeg failed: {error}") from None
        if done.returncode == 0:
            listing.unlink(missing_ok=True)
            return target
        job.say("Re-encoding the clips so they fit together")
    raise JobError(f"ffmpeg could not join the clips: {done.stderr.strip()[-300:]}")
