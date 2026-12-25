"""YouTube Data API: credentials, resumable upload, thumbnails, playlists and statistics."""

from __future__ import annotations

import json
import logging
import os
import random
import sys
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

import httplib2
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from yt_automator.config import Settings
from yt_automator.errors import UploadError, YouTubeAuthError

logger = logging.getLogger(__name__)

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
MANAGE_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"  # statistics, playlists, approval
SCOPES = [UPLOAD_SCOPE, MANAGE_SCOPE]

_CHUNK = 8 * 1024 * 1024
_MAX_RETRIES = 6
_RETRY_CODES = {500, 502, 503, 504}
_NETWORK_ERRORS = (httplib2.HttpLib2Error, OSError)


def _save_private(path: Path, text: str) -> None:
    """Creates the file readable by the owner only."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_secret_files(settings: Settings) -> None:
    """In CI the credentials arrive as environment variables; the Google libraries need files."""
    for variable, path in (("YOUTUBE_TOKEN", settings.token_file),
                           ("YOUTUBE_CLIENT_SECRETS", settings.client_secrets_file)):
        value = os.getenv(variable, "").strip()
        if value:
            try:
                json.loads(value)
            except ValueError as exc:
                raise YouTubeAuthError(f"The {variable} secret is not valid JSON") from exc
            _save_private(path, value)


def load_credentials(settings: Settings) -> Credentials:
    """Loads and refreshes the stored token. Never opens a browser, so CI cannot hang on it."""
    help_text = "Run 'python -m yt_automator auth' on your computer and update the YOUTUBE_TOKEN secret."
    if not settings.token_file.exists():
        raise YouTubeAuthError(f"No YouTube token found. {help_text}")
    try:
        # The scopes stored in the file are kept: asking for others would make the refresh fail.
        credentials = Credentials.from_authorized_user_file(str(settings.token_file))
        if not credentials.valid:
            credentials.refresh(Request())
            _save_private(settings.token_file, credentials.to_json())
    except (ValueError, RefreshError) as exc:
        raise YouTubeAuthError(f"The YouTube token is invalid or revoked ({exc}). {help_text}") from exc
    except GoogleAuthError as exc:
        raise YouTubeAuthError(f"The YouTube token could not be refreshed: {exc}") from exc
    return credentials


def authorize(settings: Settings) -> None:
    """Interactive sign-in for a computer with a browser."""
    if not sys.stdin.isatty():
        raise YouTubeAuthError("'auth' needs an interactive terminal and a browser")
    if not settings.client_secrets_file.exists():
        raise YouTubeAuthError(f"OAuth client file not found: {settings.client_secrets_file}")
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.client_secrets_file), SCOPES)
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    _save_private(settings.token_file, credentials.to_json())


def next_publish_time(settings: Settings, now: datetime | None = None) -> str:
    """The next occurrence of PUBLISH_TIME at least 15 minutes ahead, in UTC."""
    zone = ZoneInfo(settings.publish_timezone)
    now = (now or datetime.now(UTC)).astimezone(zone)
    target = datetime.combine(now.date(), clock_time.fromisoformat(settings.publish_time), zone)
    if target < now + timedelta(minutes=15):
        target = datetime.combine(now.date() + timedelta(days=1), target.timetz())
    return target.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_tags(tags: Iterable[str]) -> list[str]:
    """YouTube allows 500 characters in total; a tag with a space counts two extra for quotes."""
    result: list[str] = []
    used = 0
    for tag in tags:
        tag = " ".join(str(tag).replace("<", "").replace(">", "").replace(",", " ").split()).strip("#")
        cost = len(tag) + (2 if " " in tag else 0) + 1
        if tag and tag.lower() not in {t.lower() for t in result} and used + cost <= 480:
            result.append(tag)
            used += cost
    return result


def build_body(settings: Settings, title: str, description: str, tags: list[str], is_short: bool) -> dict:
    title = " ".join(title.replace("<", "").replace(">", "").split())
    description = description.replace("<", "").replace(">", "")
    if is_short:
        if "#shorts" not in title.lower() and len(title) <= 92:
            title += " #Shorts"
        if "#shorts" not in description.lower():
            description += "\n\n#Shorts"
    status = {"privacyStatus": settings.privacy_status, "selfDeclaredMadeForKids": False}
    if settings.approval_mode:
        status["privacyStatus"] = "private"
    elif settings.publish_time and settings.privacy_status == "public":
        # YouTube accepts a schedule only for videos that are private until then.
        status |= {"privacyStatus": "private", "publishAt": next_publish_time(settings)}
    if settings.synthetic_media:
        status["containsSyntheticMedia"] = True
    return {
        "snippet": {"title": title[:100], "description": description.encode()[:4900].decode(errors="ignore"),
                    "tags": clean_tags(tags), "categoryId": settings.youtube_category_id},
        "status": status,
    }


class YouTube:
    def __init__(self, settings: Settings, service=None):
        self.settings = settings
        self.scopes = set(SCOPES)
        if service is None:
            credentials = load_credentials(settings)
            self.scopes = set(credentials.scopes or [])
            service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
        self.service = service

    @property
    def can_manage(self) -> bool:
        return MANAGE_SCOPE in self.scopes

    def upload(self, video: Path, body: dict) -> str:
        """Resumable upload. After an interruption it continues from the last confirmed chunk."""
        media = MediaFileUpload(str(video), chunksize=_CHUNK, resumable=True, mimetype="video/mp4")
        request = self.service.videos().insert(part="snippet,status", body=body, media_body=media)
        failures, response = 0, None
        while response is None:
            try:
                _, response = request.next_chunk()
                failures = 0
                continue
            except HttpError as exc:
                if exc.resp.status not in _RETRY_CODES:
                    raise UploadError(f"YouTube rejected the upload: {exc}") from exc
                reason = f"HTTP {exc.resp.status}"
            except _NETWORK_ERRORS as exc:
                reason = type(exc).__name__
            failures += 1
            if failures > _MAX_RETRIES:
                raise UploadError(f"The upload failed after {_MAX_RETRIES} retries ({reason})")
            delay = min(2**failures + random.uniform(0, 1), 60)  # noqa: S311
            logger.warning("Upload interrupted (%s); resuming in %.0fs", reason, delay)
            time.sleep(delay)
        if not response.get("id"):
            raise UploadError("YouTube returned no video id")
        return response["id"]

    def set_thumbnail(self, video_id: str, image: Path) -> None:
        self.service.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image))).execute(num_retries=3)

    def add_to_playlist(self, video_id: str, playlist_id: str) -> None:
        body = {"snippet": {"playlistId": playlist_id,
                            "resourceId": {"kind": "youtube#video", "videoId": video_id}}}
        self.service.playlistItems().insert(part="snippet", body=body).execute(num_retries=3)

    def publish(self, video_id: str) -> None:
        """Makes an approved private video public."""
        if not self.can_manage:
            raise YouTubeAuthError("The token may only upload. Run 'python -m yt_automator auth' again.")
        items = self.service.videos().list(part="status", id=video_id).execute(num_retries=3)["items"]
        if not items:
            raise UploadError(f"Video {video_id} does not exist on this channel")
        # An update replaces the whole status part, so the current values are sent back.
        writable = ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids",
                    "containsSyntheticMedia")
        status = {k: v for k, v in items[0]["status"].items() if k in writable}
        status["privacyStatus"] = "public"
        self.service.videos().update(part="status", body={"id": video_id, "status": status}).execute(num_retries=3)

    def statistics(self, video_ids: list[str]) -> dict[str, dict[str, int]]:
        result = {}
        for i in range(0, len(video_ids), 50):
            response = self.service.videos().list(
                part="statistics", id=",".join(video_ids[i : i + 50]), maxResults=50).execute(num_retries=3)
            for item in response.get("items", []):
                s = item["statistics"]
                result[item["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                                      "comments": int(s.get("commentCount", 0))}
        return result
