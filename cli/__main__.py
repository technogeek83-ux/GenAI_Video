"""The command-line tools:

    python -m cli images  input\\prompts\\sportswear.txt     stills from prompt files
    python -m cli videos  input\\prompts\\petals_video.txt   videos from prompt files
    python -m cli prompts input\\briefs\\petals.md           a prompt file from a story script

Add --help after a tool's name for its options.
"""

import importlib
import sys

from .common import run

TOOLS = {"images": "stills from prompt files", "videos": "videos from prompt files",
         "prompts": "a prompt file from a story script in input\\briefs"}

def main():
    if len(sys.argv) < 2 or sys.argv[1] not in TOOLS:
        print("Use: python -m cli <tool> ...  (add --help after the tool for its options)")
        for name, use in TOOLS.items():
            print(f"  {name:8} {use}")
        sys.exit(2)
    tool = sys.argv.pop(1)
    run(importlib.import_module(f"cli.{tool}").main)


if __name__ == "__main__":
    main()
