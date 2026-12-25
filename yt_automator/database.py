"""SQLite persistence: publishing history, the manual queue, used footage and view counts."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
_TABLES = ("video_history", "topics_queue", "used_assets", "neuron_usage")


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed on success, rolled back on error, always closed."""
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _migrate(self) -> None:
        with self._connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS topics_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT, entry_type TEXT NOT NULL, video_format TEXT NOT NULL,
                content TEXT NOT NULL, status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS video_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, video_format TEXT NOT NULL,
                topic TEXT NOT NULL, title TEXT NOT NULL, script TEXT NOT NULL, description TEXT DEFAULT '',
                tags TEXT DEFAULT '', youtube_video_id TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS used_assets (
                asset TEXT PRIMARY KEY, used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
            conn.execute("CREATE TABLE IF NOT EXISTS neuron_usage (day TEXT PRIMARY KEY, neurons INTEGER NOT NULL)")
            # Columns added after v1; databases created by v1 are upgraded in place.
            added = {
                "video_history": {
                    "category": "TEXT DEFAULT ''", "status": "TEXT DEFAULT 'published'",
                    "duration": "REAL DEFAULT 0", "voice": "TEXT DEFAULT ''",
                    "views": "INTEGER", "likes": "INTEGER", "comments": "INTEGER",
                },
                "topics_queue": {
                    "source_key": "TEXT", "attempts": "INTEGER DEFAULT 0", "last_error": "TEXT DEFAULT ''",
                },
            }
            for table, columns in added.items():
                existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
                for name, ddl in columns.items():
                    if name not in existing:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_history_format ON video_history(video_format)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_status ON topics_queue(video_format, status)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_queue_source ON topics_queue(source_key)")

    # --- History -----------------------------------------------------------------------------

    def history(self, video_format: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Published videos, newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM video_history WHERE (?1 IS NULL OR video_format = ?1) ORDER BY id DESC LIMIT ?2",
                (video_format, -1 if limit is None else limit),
            )
            return [dict(r) for r in rows]

    def record_video(self, *, run_id: str, video_format: str, topic: str, title: str, script: str,
                     description: str, tags: list[str], youtube_video_id: str, category: str = "",
                     status: str = "published", duration: float = 0, voice: str = "",
                     assets: list[str] | None = None, queue_id: int | None = None) -> int:
        """Stores an uploaded video, its footage and its queue entry in one transaction."""
        with self._connect() as conn:
            cursor = conn.execute(
                """INSERT INTO video_history (run_id, video_format, topic, title, script, description, tags,
                   youtube_video_id, category, status, duration, voice) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (run_id, video_format, topic, title, script, description, ",".join(tags), youtube_video_id,
                 category, status, duration, voice),
            )
            conn.executemany("INSERT OR REPLACE INTO used_assets (asset) VALUES (?)",
                             [(a,) for a in assets or []])
            if queue_id is not None:
                conn.execute("UPDATE topics_queue SET status = 'completed', last_error = '' WHERE id = ?",
                             (queue_id,))
            return int(cursor.lastrowid or 0)

    def set_video_status(self, video_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE video_history SET status = ? WHERE youtube_video_id = ?", (status, video_id))

    def update_stats(self, stats: dict[str, dict[str, int]]) -> None:
        with self._connect() as conn:
            conn.executemany(
                "UPDATE video_history SET views = ?, likes = ?, comments = ? WHERE youtube_video_id = ?",
                [(s["views"], s["likes"], s["comments"], vid) for vid, s in stats.items()],
            )

    def recent_assets(self, limit: int = 600) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT asset FROM used_assets ORDER BY used_at DESC LIMIT ?", (limit,))
            return {r["asset"] for r in rows}

    def reserve_neurons(self, amount: int, limit: int) -> bool:
        """Counts a picture against today's (UTC) free allowance. False if it does not fit any more."""
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO neuron_usage VALUES (date('now'), 0)")
            cursor = conn.execute("UPDATE neuron_usage SET neurons = neurons + ?1 "
                                  "WHERE day = date('now') AND neurons + ?1 <= ?2", (amount, limit))
            return cursor.rowcount > 0

    # --- Manual queue ------------------------------------------------------------------------

    def enqueue(self, entry_type: str, video_format: str, content: str, *, once: bool = False) -> bool:
        """Adds a queue entry. With ``once``, content that was ever queued this way is ignored."""
        key = None
        if once:
            digest = "|".join((entry_type, video_format, " ".join(content.split())))
            key = hashlib.sha256(digest.encode()).hexdigest()
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO topics_queue (entry_type, video_format, content, source_key) "
                "VALUES (?,?,?,?)", (entry_type, video_format, content.strip(), key))
            return cursor.rowcount > 0

    def recover_interrupted(self) -> None:
        """Returns entries left 'processing' by a crashed run to the queue."""
        with self._connect() as conn:
            conn.execute("UPDATE topics_queue SET status = 'pending' WHERE status = 'processing'")

    def claim_next(self, video_format: str, exclude: set[int] | None = None) -> dict[str, Any] | None:
        """Takes the oldest pending entry; it stays claimed until completed or released."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM topics_queue WHERE video_format = ? AND status = 'pending' "
                                "ORDER BY id", (video_format,)).fetchall()
            row = next((r for r in rows if r["id"] not in (exclude or set())), None)
            if row is None:
                return None
            conn.execute("UPDATE topics_queue SET status = 'processing' WHERE id = ?", (row["id"],))
            return dict(row)

    def release(self, entry_id: int, error: str = "") -> None:
        """Puts an unfinished entry back. After MAX_ATTEMPTS errors it is marked failed instead."""
        with self._connect() as conn:
            conn.execute(
                """UPDATE topics_queue SET attempts = attempts + ?1, last_error = ?2,
                   status = CASE WHEN attempts + ?1 >= ?3 THEN 'failed' ELSE 'pending' END WHERE id = ?4""",
                (1 if error else 0, error[:500], MAX_ATTEMPTS, entry_id))

    def queue(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM topics_queue ORDER BY id")]

    # --- Portable state ----------------------------------------------------------------------

    def export_state(self, path: Path) -> int:
        """Writes every row as JSON lines, a text format that git stores and diffs well."""
        count = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with self._connect() as conn, temporary.open("w", encoding="utf-8") as fh:
            for table in _TABLES:
                for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):  # noqa: S608
                    fh.write(json.dumps({"table": table, "row": dict(row)}, ensure_ascii=False) + "\n")
                    count += 1
        temporary.replace(path)
        return count

    def import_state(self, path: Path) -> int:
        """Loads an export. Rows with the same primary key are replaced."""
        count = 0
        with self._connect() as conn, path.open(encoding="utf-8") as fh:
            columns = {t: {r["name"] for r in conn.execute(f"PRAGMA table_info({t})")} for t in _TABLES}
            for line in fh:
                if not line.strip():
                    continue
                record = json.loads(line)
                table = record["table"]
                if table not in columns:
                    raise ValueError(f"Unknown table in state file: {table}")
                row = {k: v for k, v in record["row"].items() if k in columns[table]}
                names, marks = ", ".join(row), ", ".join("?" * len(row))
                conn.execute(f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})",  # noqa: S608
                             tuple(row.values()))
                count += 1
        return count
