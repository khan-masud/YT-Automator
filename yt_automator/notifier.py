"""Run summary for Telegram, Discord and the GitHub Actions page."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import requests

from yt_automator.config import Settings
from yt_automator.models import JobResult

logger = logging.getLogger(__name__)
_ICONS = {"published": "✅", "scheduled": "🕒", "pending_approval": "👀",
          "rendered": "🎬", "skipped": "⏭️", "failed": "❌"}


def format_summary(channel: str, results: list[JobResult], notes: list[str]) -> str:
    good = sum(r.ok for r in results)
    lines = [f"YT Automator ({channel}): {good}/{len(results)} videos completed"]
    for r in results:
        lines.append(f"{_ICONS.get(r.status, '•')} {r.video_format} {r.status.replace('_', ' ')}: {r.title or '-'}")
        if r.video_id:
            # Studio opens private videos for review; the public link works only after publishing.
            private = r.status in ("pending_approval", "scheduled")
            lines.append(f"https://studio.youtube.com/video/{r.video_id}/edit" if private
                         else f"https://youtu.be/{r.video_id}")
        if r.error:
            lines.append(f"Reason: {r.error[:300]}")
        lines += [f"⚠️ {w[:200]}" for w in r.warnings]
    lines += [f"⚠️ {n[:300]}" for n in notes]
    return "\n".join(lines)


def notify(settings: Settings, text: str) -> None:
    """Sends the summary everywhere that is configured. A failure here never fails the run."""
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as fh:
            fh.write(text.replace("\n", "  \n") + "\n")
    if settings.telegram_bot_token and settings.telegram_chat_id:
        _post("Telegram", f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
              {"chat_id": settings.telegram_chat_id, "text": text[:4000], "disable_web_page_preview": True})
    if settings.discord_webhook_url:
        _post("Discord", settings.discord_webhook_url,
              {"content": text[:1900], "allowed_mentions": {"parse": []}})


def _post(name: str, url: str, payload: dict) -> None:
    try:
        response = requests.post(url, json=payload, timeout=15)
    except requests.RequestException as exc:
        # The URL holds the credential, and exception texts contain the URL: log the type only.
        logger.warning("%s notification failed: %s", name, type(exc).__name__)
        return
    if not response.ok:
        logger.warning("%s notification failed: HTTP %s", name, response.status_code)
