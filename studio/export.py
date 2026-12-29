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


def free_path(folder, stem, ext):
    """folder/stem.ext, or stem-2.ext and so on if that name is taken: nothing is overwritten."""
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        path = folder / (stem + (f"-{number}" if number > 1 else "") + ext)
        if not path.exists():
            return path
    raise JobError("could not find a free file name")


def ffmpeg(args, what, timeout=600):
    """Run ffmpeg with these arguments, or raise JobError saying what failed."""
    check_available()
    try:
        done = subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error"] + [str(a) for a in args],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise JobError(f"ffmpeg failed while {what}: {error}") from None
    if done.returncode != 0:
        raise JobError(f"ffmpeg could not finish {what}: {done.stderr.strip()[-300:]}")


def last_frame(video, folder, stem):
    """Save the last frame of a video as folder/stem.png and return its path."""
    target = free_path(folder, stem, ".png")
    ffmpeg(["-sseof", "-0.3", "-i", video, "-frames:v", "1", "-update", "1", target], "taking the last frame")
    if not target.is_file():
        raise JobError("ffmpeg did not write the last frame")
    return target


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


# Frame size for each shape: a rough cut is for timing, so 720 lines is plenty.
ANIMATIC_SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "4:3": (960, 720), "3:4": (720, 960),
                  "1:1": (720, 720), "21:9": (1680, 720)}
FPS = 24


def build_animatic(job, segments, ratio, music, folder, stem):
    """A rough cut: one clip per shot, of exactly its length, then the music under all of it.

    segments: [(kind, path, seconds)], kind "take" (trimmed, or held on its last frame if short),
    "still" (held for the length) or "slate" (a dark card, path None). Returns the movie's path."""
    check_available()
    width, height = ANIMATIC_SIZES.get(ratio, ANIMATIC_SIZES["16:9"])
    fit = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={FPS},format=yuv420p")
    encode = ["-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-r", FPS]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    work = free_path(folder, f".animatic-{stamp}", "")
    work.mkdir(parents=True)
    try:
        parts = []
        for number, (kind, path, seconds) in enumerate(segments, 1):
            job.check()
            job.say(f"Rough cut: shot {number} of {len(segments)}", int(number * 90 / len(segments)))
            part = work / f"{number:03d}.mp4"
            if kind == "take":
                args = ["-i", path, "-vf", f"{fit},tpad=stop_mode=clone:stop_duration={seconds}"]
            elif kind == "still":
                args = ["-loop", "1", "-framerate", FPS, "-t", seconds, "-i", path, "-vf", fit]
            else:
                args = ["-f", "lavfi", "-i", f"color=c=0x1c1c22:s={width}x{height}:r={FPS}", "-vf", fit]
            # -xerror: a picture that won't decode stops ffmpeg, where a looping still would retry it forever
            ffmpeg(["-xerror"] + args + ["-t", seconds] + encode + [part], f"making shot {number} of the rough cut", timeout=120)
            parts.append(part)
        listing = work / "parts.txt"
        listing.write_text("".join(concat_line(p) + "\n" for p in parts), encoding="utf-8")
        target = free_path(folder, f"{stem}-animatic-{stamp}", ".mp4")
        job.check()
        job.say("Rough cut: joining the shots" + (" and adding the music" if music else ""), 95)
        joined = ["-f", "concat", "-safe", "0", "-i", listing]
        if music:
            total = sum(seconds for _, _, seconds in segments)
            ffmpeg(joined + ["-i", music, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                             "-t", total, target], "adding the music")
        else:
            ffmpeg(joined + ["-c", "copy", target], "joining the rough cut")
        return target
    finally:
        shutil.rmtree(work, ignore_errors=True)
