"""Entry point. The tool itself lives in cli/prompts.py."""

from cli.common import run
from cli.prompts import main

if __name__ == "__main__":
    run(main)
