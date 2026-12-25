"""Convenience entry point: ``python main.py`` is the same as ``python -m yt_automator run``."""

import sys

from yt_automator.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["run"]))
