"""Paths, host and model names shared by everything, and the API key.

The key is read from the first of: .env in this project's folder, .env in the folder above
(where earlier versions kept it), or the AGNES_API_KEY environment variable.
"""

import os
from pathlib import Path

from .errors import ConfigError

# Where things live. Nothing else in the project spells a folder out.
PROJECT = Path(__file__).resolve().parent.parent
INPUT = PROJECT / "input"
PROMPTS = INPUT / "prompts"  # prompt files, one prompt per line
BRIEFS = INPUT / "briefs"  # story scripts for python -m cli prompts
REFERENCES = INPUT / "references"  # face reference photos
OUTPUT = PROJECT / "output"  # studio projects, one folder each
BATCH = OUTPUT / "batch"  # results of the command-line tools, one folder per prompt file
ENV_FILE = PROJECT / ".env"  # where a new key is saved; git ignores it
ENV_FILES = [ENV_FILE, PROJECT.parent / ".env"]

HOST = "https://apihub.agnes-ai.com"
URL = HOST + "/v1/chat/completions"
MODEL = "agnes-3.0-flash"  # text
IMAGE_MODEL = "agnes-image-2.5-flash"
VIDEO_MODEL = "agnes-video-2.5-flash"  # free during Agnes's promotion


def _key_in(path):
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and name.strip() == "AGNES_API_KEY":
            return value.strip().strip("\"'") or None
    return None


def load_api_key():
    for path in ENV_FILES:
        key = _key_in(path)
        if key:
            return key
    key = os.environ.get("AGNES_API_KEY", "").strip()
    if key:
        return key
    raise ConfigError(f"AGNES_API_KEY is missing: put it in {ENV_FILE}")


def save_api_key(key):
    """Write the key to the project's .env (keeping any other lines) and return the file's path."""
    key = key.strip().strip("\"'")
    if not key or any(c.isspace() for c in key):
        raise ConfigError("That does not look like an API key")
    lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines() if ENV_FILE.is_file() else []
    lines = [l for l in lines if l.strip().removeprefix("export ").partition("=")[0].strip() != "AGNES_API_KEY"]
    ENV_FILE.write_text("\n".join(lines + [f"AGNES_API_KEY={key}"]) + "\n", encoding="utf-8")
    return ENV_FILE
