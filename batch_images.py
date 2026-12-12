"""Entry point. The tool itself lives in cli/images.py."""

from cli.common import run
from cli.images import main

if __name__ == "__main__":
    run(main)
