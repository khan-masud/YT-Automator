import sqlite3

from yt_automator import topic_queue
from yt_automator.database import MAX_ATTEMPTS, Database


def test_v1_database_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE video_history (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, "
                     "video_format TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL, script TEXT NOT NULL, "
                     "description TEXT, tags TEXT, youtube_video_id TEXT, created_at TIMESTAMP)")
        conn.execute("CREATE TABLE topics_queue (id INTEGER PRIMARY KEY AUTOINCREMENT, entry_type TEXT NOT NULL, "
                     "video_format TEXT NOT NULL, content TEXT NOT NULL, status TEXT, created_at TIMESTAMP)")
        conn.execute("INSERT INTO video_history (run_id, video_format, topic, title, script) "
                     "VALUES ('r','short','t','T','s')")
    conn.close()
    row = Database(path).history()[0]
    assert row["topic"] == "t" and row["category"] == "" and row["views"] is None


def test_file_line_is_produced_once_across_fresh_checkouts(tmp_path, db):
    queue = tmp_path / "q.txt"
    queue.write_text("# comment\ntopic|short|Octopus hearts\nbroken\ntopic|tall|x\nscript|long|a | b\n")
    assert topic_queue.sync_file(db, queue) == 2
    entry = db.claim_next("short")
    db.record_video(run_id="r", video_format="short", topic="t", title="t", script="s", description="", tags=[],
                    youtube_video_id="v", queue_id=entry["id"])
    # The next run: new checkout, database restored from the exported state.
    db.export_state(tmp_path / "state.jsonl")
    restored = Database(tmp_path / "new.db")
    restored.import_state(tmp_path / "state.jsonl")
    assert topic_queue.sync_file(restored, queue) == 0
    assert restored.claim_next("short") is None
    assert restored.claim_next("long")["content"] == "a | b"


def test_failed_entry_is_retried_then_given_up(db):
    db.enqueue("topic", "short", "x")
    for _ in range(MAX_ATTEMPTS):
        db.release(db.claim_next("short")["id"], "boom")
    assert db.claim_next("short") is None
    assert db.queue()[0]["status"] == "failed" and db.queue()[0]["last_error"] == "boom"


def test_dry_run_and_crash_do_not_use_up_an_entry(db):
    db.enqueue("topic", "short", "x")
    for _ in range(MAX_ATTEMPTS + 1):
        db.release(db.claim_next("short")["id"])
    assert db.claim_next("short")
    db.recover_interrupted()
    assert db.claim_next("short")


def test_state_round_trip_keeps_unicode(tmp_path, db, record):
    record("বাংলা \n বিষয়", assets=["pexels:video:1"])
    db.export_state(tmp_path / "s.jsonl")
    other = Database(tmp_path / "o.db")
    other.import_state(tmp_path / "s.jsonl")
    assert other.history() == db.history() and other.recent_assets() == {"pexels:video:1"}
