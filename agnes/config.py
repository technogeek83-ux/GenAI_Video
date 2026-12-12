"""Paths, host and model names shared by everything. The API key comes from the .env file
in the parent folder of this project."""

from pathlib import Path

from .errors import ConfigError

# Where things live. Nothing else in the project spells a folder out.
PROJECT = Path(__file__).resolve().parent.parent
INPUT = PROJECT / "input"
PROMPTS = INPUT / "prompts"  # prompt files, one prompt per line
BRIEFS = INPUT / "briefs"  # story scripts for generate_prompts.py
REFERENCES = INPUT / "references"  # face reference photos
OUTPUT = PROJECT / "output"  # studio projects, one folder each
BATCH = OUTPUT / "batch"  # results of the command-line tools, one folder per prompt file
ENV_FILE = PROJECT.parent / ".env"

HOST = "https://apihub.agnes-ai.com"
URL = HOST + "/v1/chat/completions"
MODEL = "agnes-3.0-flash"  # text
IMAGE_MODEL = "agnes-image-2.5-flash"
VIDEO_MODEL = "agnes-video-2.5-flash"  # free during Agnes's promotion


def load_api_key():
    if not ENV_FILE.is_file():
        raise ConfigError(f"{ENV_FILE} not found")
    for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and name.strip() == "AGNES_API_KEY":
            value = value.strip().strip("\"'")
            if value:
                return value
    raise ConfigError(f"AGNES_API_KEY is missing or empty in {ENV_FILE}")
