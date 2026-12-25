"""The whole pipeline with real rendering and fake network services."""

from dataclasses import replace

import pytest
from conftest import FakeAI, words_for

from yt_automator import pipeline as module
from yt_automator.cli import main
from yt_automator.config import FormatSpec
from yt_automator.models import Clip, Script, Section
from yt_automator.pipeline import Pipeline, chapters
from yt_automator.report import write_report
from yt_automator.research import Source

TEXT = "Honey never spoils in a sealed jar. Bacteria cannot live there."


class FakeYouTube:
    def __init__(self, error=None):
        self.uploads, self.error = [], error

    def upload(self, video, body):
        if self.error:
            raise self.error
        self.uploads.append(body)
        return f"video{len(self.uploads)}"

    def set_thumbnail(self, *_):
        raise OSError("not allowed")


@pytest.fixture
def world(settings, db, tmp_path, make_media, monkeypatch):
    for name in ("short", "long"):
        monkeypatch.setitem(module.FORMATS, name, FormatSpec(name, (270, 480), "portrait", 1.5, "9:16", 5, 50, 1, 60))
    voice, clip = make_media("v.mp3", "sine=duration=4.4"), make_media("c.jpg", "color=red:s=300x300", "-frames:v", "1")

    def synthesize(text, voice_name, out, _):
        out.write_bytes(voice.read_bytes())
        return words_for(text), voice_name

    class Visuals:
        def fetch(self, shots, spec, folder):
            return [Clip(str(clip), "image", "Ann") for _ in shots], ["pexels:photo:1"]

    monkeypatch.setattr(module.tts, "synthesize", synthesize)
    ai = FakeAI(
        TopicIdeas={"topics": [{"title": "Honey never spoils in a jar", "category": "food"}]},
        DuplicateIndexes={"duplicate_indexes": []}, Hooks={"hooks": []},
        Review={"issues": [], "hook_score": 9, "pacing_score": 9, "clarity_score": 9, "improvements": []},
        ScriptOut=lambda _: {"title": "Honey never spoils", "description": "D", "tags": ["honey"],
                             "thumbnail_text": "NEVER SPOILS", "sections": [{"heading": "", "text": TEXT}]},
        Metadata={"title": "My own title", "description": "D", "tags": [], "thumbnail_text": ""})

    class Research:
        def research(self, topic):
            return [Source("Honey", "text")]

        def popular_subjects(self):
            return ["Bee"]

    def build(youtube, **changes):
        return Pipeline(replace(settings, **changes), db, ai, youtube=youtube, visuals=Visuals(), researcher=Research())
    return build


def test_publishes_records_and_then_refuses_the_same_topic(world, db):
    youtube = FakeYouTube()
    first, second = world(youtube).run(["short", "long"])
    assert (first.status, first.video_id) == ("published", "video1")
    row = db.history()[0]
    assert row["topic"] == "Honey never spoils in a jar" and row["category"] == "food"
    assert "Footage: Ann" in youtube.uploads[0]["snippet"]["description"]
    assert "https://en.wikipedia.org/wiki/Honey" in youtube.uploads[0]["snippet"]["description"]
    assert db.recent_assets() == {"pexels:photo:1"}
    assert second.status == "skipped" and len(youtube.uploads) == 1


def test_dry_run_leaves_no_trace(world, db):
    db.enqueue("topic", "short", "My topic about bees")
    result = world(None).run(["short"])[0]
    assert result.status == "rendered" and result.path
    assert db.history() == [] and db.queue()[0]["status"] == "pending" and db.queue()[0]["attempts"] == 0


def test_failed_upload_returns_the_entry_and_other_jobs_continue(world, db):
    db.enqueue("script", "short", TEXT)
    results = world(FakeYouTube(RuntimeError("offline"))).run(["short", "long"])
    assert [r.status for r in results] == ["failed", "failed"]
    assert db.queue()[0]["status"] == "pending" and db.queue()[0]["attempts"] == 1


def test_user_script_is_kept_verbatim_and_thumbnail_problem_is_a_warning(world, db):
    db.enqueue("script", "long", TEXT)
    ai_title = world(FakeYouTube())
    ai_title.ai.answers["Metadata"]["thumbnail_text"] = "HI"
    result = ai_title.run(["long"])[0]
    assert result.status == "published" and db.history()[0]["script"] == TEXT
    assert any("thumbnail" in w for w in result.warnings)


def test_approval_mode(world, db):
    youtube = FakeYouTube()
    assert world(youtube, approval_mode=True).run(["short"])[0].status == "pending_approval"
    assert youtube.uploads[0]["status"]["privacyStatus"] == "private"


def test_chapters_follow_youtube_rules():
    sections = [Section(f"Part {i}", "word " * 50) for i in range(4)]
    script = Script("t", sections, "", [])
    text = chapters(script, words_for(script.text))
    assert text.splitlines()[1] == "0:00 Part 0" and len(text.splitlines()) == 5
    assert chapters(script, words_for(script.text, 0.1)) == ""


def test_report_escapes_titles(db, record, tmp_path):
    record("<script>alert(1)</script>")
    write_report(db, "c", tmp_path / "r.html")
    assert "<script>" not in (tmp_path / "r.html").read_text()


def test_cli_reports_errors_without_a_traceback(monkeypatch, capsys):
    monkeypatch.setenv("CHANNEL", "missing-channel")
    assert main(["doctor"]) == 1
    assert "Channel profile not found" in capsys.readouterr().err
