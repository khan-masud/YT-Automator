"""Imports ``topics_queue.txt`` into the database queue.

Each line is ``type|format|content``. The file is never modified: the database remembers
which lines it has seen, so a line is produced once even though CI checks out a fresh copy
of the file on every run.
"""

from __future__ import annotations

import logging
from pathlib import Path

from yt_automator.config import FORMATS
from yt_automator.database import Database

logger = logging.getLogger(__name__)
ENTRY_TYPES = ("topic", "script")


def parse_line(line: str) -> tuple[str, str, str] | None:
    """Returns (type, format, content), or None for blanks and comments. Raises on bad lines."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = [p.strip() for p in line.split("|", 2)]
    if len(parts) != 3 or not parts[2]:
        raise ValueError("expected type|format|content")
    entry_type, video_format = parts[0].lower(), parts[1].lower()
    if entry_type not in ENTRY_TYPES:
        raise ValueError(f"unknown type '{parts[0]}'")
    if video_format not in FORMATS:
        raise ValueError(f"unknown format '{parts[1]}'")
    return entry_type, video_format, parts[2]


def sync_file(db: Database, path: Path) -> int:
    """Queues lines not seen before and returns how many were added."""
    if not path.exists():
        return 0
    added = 0
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            entry = parse_line(line)
        except ValueError as exc:
            logger.warning("%s line %d ignored: %s", path.name, number, exc)
            continue
        if entry and db.enqueue(*entry, once=True):
            added += 1
    if added:
        logger.info("Queued %d new entries from %s", added, path.name)
    return added
