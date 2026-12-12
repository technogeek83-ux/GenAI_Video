"""Entry point. The tool itself lives in cli/videos.py."""

from cli.common import run
from cli.videos import main

if __name__ == "__main__":
    run(main)
