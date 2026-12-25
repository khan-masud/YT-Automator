import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import requests
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

from yt_automator import notifier, youtube
from yt_automator.errors import UploadError, YouTubeAuthError
from yt_automator.models import JobResult


def with_settings(settings, **values):
    from dataclasses import replace
    return replace(settings, **values)


def test_revoked_token_fails_without_opening_a_browser(settings, monkeypatch):
    settings.token_file.write_text(json.dumps({"refresh_token": "r", "client_id": "c", "client_secret": "s",
                                               "scopes": [youtube.UPLOAD_SCOPE]}))

    def refresh(self, request):
        assert self.scopes == [youtube.UPLOAD_SCOPE]  # v1 tokens keep working
        raise RefreshError("invalid_grant")

    monkeypatch.setattr(youtube.Credentials, "refresh", refresh)
    monkeypatch.setattr(youtube.InstalledAppFlow, "from_client_secrets_file", lambda *a: pytest.fail("browser flow"))
    with pytest.raises(YouTubeAuthError, match="auth"):
        youtube.load_credentials(settings)


def test_body_respects_limits(settings):
    body = youtube.build_body(settings, "<b> " + "x" * 95, "ঢ" * 5000, ["a b", "A B", "x" * 600, "c,d"], True)
    assert len(body["snippet"]["title"]) <= 100 and "<" not in body["snippet"]["title"]
    assert len(body["snippet"]["description"].encode()) <= 5000
    assert body["snippet"]["tags"] == ["a b", "c d"]
    assert body["status"]["privacyStatus"] == "public" and "containsSyntheticMedia" not in body["status"]


def test_approval_and_schedule_upload_privately(settings):
    body = youtube.build_body(with_settings(settings, approval_mode=True, publish_time="10:00"), "t", "d", [], False)
    assert body["status"]["privacyStatus"] == "private" and "publishAt" not in body["status"]
    body = youtube.build_body(with_settings(settings, publish_time="10:00"), "t", "d", [], False)
    assert body["status"]["privacyStatus"] == "private" and body["status"]["publishAt"].endswith("T10:00:00Z")


def test_publish_time_uses_the_time_zone(settings):
    s = with_settings(settings, publish_time="18:00", publish_timezone="Asia/Dhaka")
    assert youtube.next_publish_time(s, datetime(2026, 1, 1, 10, tzinfo=UTC)) == "2026-01-01T12:00:00Z"
    assert youtube.next_publish_time(s, datetime(2026, 1, 1, 11, 50, tzinfo=UTC)) == "2026-01-02T12:00:00Z"


def uploader(settings, tmp_path, monkeypatch, *steps):
    monkeypatch.setattr(youtube.time, "sleep", lambda _: None)
    steps = list(steps)

    def next_chunk():
        step = steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return None, step

    request = SimpleNamespace(next_chunk=next_chunk)
    service = SimpleNamespace(videos=lambda: SimpleNamespace(insert=lambda **_: request))
    (tmp_path / "v.mp4").write_bytes(b"x")
    return youtube.YouTube(settings, service), tmp_path / "v.mp4"


def http_error(status):
    return HttpError(SimpleNamespace(status=status, reason="r"), b"{}")


def test_upload_resumes_after_interruptions(settings, tmp_path, monkeypatch):
    yt, video = uploader(settings, tmp_path, monkeypatch, http_error(503), ConnectionResetError(), None, {"id": "abc"})
    assert yt.upload(video, {}) == "abc"


def test_quota_error_is_not_retried(settings, tmp_path, monkeypatch):
    yt, video = uploader(settings, tmp_path, monkeypatch, http_error(403))
    with pytest.raises(UploadError):
        yt.upload(video, {})


def test_notification_failure_does_not_leak_the_token(settings, monkeypatch, caplog):
    def fail(url, **_):
        raise requests.ConnectionError(f"cannot reach {url}")

    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(notifier.requests, "post", fail)
    notifier.notify(with_settings(settings, telegram_bot_token="123:SECRET", telegram_chat_id="1"), "hi")
    assert "failed" in caplog.text and "SECRET" not in caplog.text


def test_summary_links_private_videos_to_studio():
    text = notifier.format_summary("c", [JobResult("short", "pending_approval", "T", "id1"),
                                         JobResult("long", "failed", error="boom")], ["note"])
    assert "studio.youtube.com/video/id1" in text and "1/2" in text and "Reason: boom" in text and "note" in text
