import subprocess
from pathlib import Path

import pytest

from yt_automator.config import Settings
from yt_automator.database import Database
from yt_automator.models import Word


class FakeAI:
    """Answers by schema name. A list is consumed one answer per call."""

    def __init__(self, **answers):
        self.answers, self.prompts, self.unavailable = answers, [], {}

    def generate(self, prompt, schema, *, temperature=1.0, writer=False):
        self.prompts.append((schema.__name__, prompt))
        answer = self.answers[schema.__name__]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if callable(answer):
            answer = answer(prompt)
        if isinstance(answer, Exception):
            raise answer
        return schema.model_validate(answer)


@pytest.fixture
def settings(tmp_path):
    return Settings(gemini_api_key="g", pexels_api_key="p", output_dir=tmp_path / "out", logs_dir=tmp_path,
                    data_dir=tmp_path, queue_file=tmp_path / "queue.txt", music_dir=tmp_path / "music",
                    token_file=tmp_path / "token.json", client_secrets_file=tmp_path / "client.json",
                    categories=("space", "food", "history", "animals"))


@pytest.fixture
def db(settings):
    return Database(settings.db_file)


@pytest.fixture
def record(db):
    def add(topic, video_format="short", category="", **extra):
        values = dict(run_id="r", video_format=video_format, topic=topic, title=topic, script="s", description="",
                      tags=[], youtube_video_id="", category=category) | extra
        return db.record_video(**values)
    return add


@pytest.fixture
def make_media(tmp_path):
    def make(name, source, *args) -> Path:
        out = tmp_path / name
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source, *args, str(out)], check=True)
        return out
    return make


def words_for(text, step=0.4):
    return [Word(t, i * step, step * 0.9) for i, t in enumerate(text.split())]
