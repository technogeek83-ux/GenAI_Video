"""Pieces the command-line tools share."""

import sys

from agnes import ConfigError, load_api_key


def read_prompts(path):
    """One prompt per line; blank lines and lines starting with # are ignored."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def collect(files):
    """Read every prompt file first, so a bad one is reported before any waiting starts.

    Returns ([(file stem, prompt number, prompt)], number of unusable files).
    """
    jobs, failed = [], 0
    for file in files:
        try:
            prompts = read_prompts(file)
        except (OSError, UnicodeDecodeError) as error:
            print(f"SKIPPED {file}: {error} (it must be a UTF-8 text file)")
            failed += 1
            continue
        if not prompts:
            print(f"SKIPPED {file}: no prompts in it")
            failed += 1
        jobs += [(file.stem, number, prompt) for number, prompt in enumerate(prompts, 1)]
    return jobs, failed


def api_key():
    try:
        return load_api_key()
    except ConfigError as error:
        sys.exit(f"FAIL: {error}")


def say(text):
    print(f"  {text}", flush=True)


def run(main):
    """Run a tool's main(). Prompts may hold characters the Windows console can't display."""
    sys.stdout.reconfigure(errors="replace")
    main()
