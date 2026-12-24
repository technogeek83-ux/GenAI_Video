"""python -m studio: start Video Studio (see launch.py)."""

import sys

from .launch import main

sys.stdout.reconfigure(errors="replace")
main()
