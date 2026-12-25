"""Turns a topic into a published video."""

from __future__ import annotations

import logging
import random
import shutil
from datetime import datetime
from pathlib import Path

from googleapiclient.errors import HttpError

from yt_automator import captions, quality, storyboard, topic_queue, tts, video_builder
from yt_automator.ai_client import AIClient
from yt_automator.config import FORMATS, Settings
from yt_automator.database import Database
from yt_automator.errors import AIError, NoUniqueTopicError, YouTubeAuthError
from yt_automator.images import ImageClient
from yt_automator.media import ensure_ffmpeg, media_duration
from yt_automator.models import Clip, JobResult, Script, Shot, Topic, Word
from yt_automator.research import Researcher
from yt_automator.script_generator import ScriptGenerator
from yt_automator.topics import DuplicateIndex, TopicSelector
from yt_automator.visuals import VisualFetcher
from yt_automator.web import make_session
from yt_automator.youtube import YouTube, build_body

logger = logging.getLogger(__name__)


def chapters(script: Script, words: list[Word]) -> str:
    """YouTube chapter list, or an empty string if YouTube's rules cannot be met."""
    if len(script.sections) < 3 or not words:
        return ""
    total = script.word_count
    marks: list[tuple[int, str]] = []
    position = 0
    for section in script.sections:
        index = min(position * len(words) // total, len(words) - 1)
        second = int(words[index].start) if position else 0
        position += len(section.text.split())
        if section.heading and (not marks or second - marks[-1][0] >= 10):
            marks.append((second, section.heading))
    if len(marks) < 3 or marks[0][0] != 0 or words[-1].end - marks[-1][0] < 10:
        return ""
    return "Chapters:\n" + "\n".join(f"{s // 60}:{s % 60:02d} {h}" for s, h in marks)


def full_description(script: Script, words: list[Word], clips: list[Clip]) -> str:
    parts = [script.description, chapters(script, words)]
    credits = sorted({c.credit for c in clips if c.credit})
    if credits:
        parts.append("Footage: " + "; ".join(credits))
    if script.source_urls:
        parts.append("Sources:\n" + "\n".join(script.source_urls))
    return "\n\n".join(p for p in parts if p)


class Pipeline:
    def __init__(self, settings: Settings, db: Database, ai: AIClient, *, youtube: YouTube | None,
                 visuals: VisualFetcher | None = None, researcher: Researcher | None = None,
                 images: ImageClient | None = None):
        """Without ``youtube`` this is a dry run: videos are rendered but not uploaded or recorded."""
        self.settings, self.db, self.ai, self.youtube = settings, db, ai, youtube
        self.visuals = visuals or VisualFetcher(settings, db, ai)
        self.images = images or ImageClient(settings, db)
        self.researcher = researcher or Researcher(ai, make_session(settings.wikimedia_contact))
        self.scripts = ScriptGenerator(settings, ai)
        self.topics = TopicSelector(settings, db, ai, self.researcher.popular_subjects)
        self._tried: set[int] = set()

    def run(self, jobs: list[str]) -> list[JobResult]:
        ensure_ffmpeg()
        self.db.recover_interrupted()
        topic_queue.sync_file(self.db, self.settings.queue_file)
        return [self.produce(video_format, number) for number, video_format in enumerate(jobs)]

    def produce(self, video_format: str, number: int = 0) -> JobResult:
        """Produces one video. Failures are returned, so that the next job still runs."""
        result = JobResult(video_format, "failed")
        entry = self.db.claim_next(video_format, self._tried)
        if entry:
            self._tried.add(entry["id"])  # a failed entry is retried on the next run, not in this one
        run_id = f"{datetime.now():%Y%m%d_%H%M%S}_{number:02d}_{video_format}"
        folder = self.settings.output_dir / run_id
        try:
            self._produce(result, entry, run_id, folder)
        except NoUniqueTopicError as exc:
            result.status, result.error = "skipped", str(exc)
            logger.error("%s skipped: %s", run_id, exc)
        except Exception as exc:
            result.error = f"{type(exc).__name__}: {exc}"
            logger.exception("%s failed", run_id)
        finally:
            for name in ("clips", "scenes"):
                shutil.rmtree(folder / name, ignore_errors=True)
        if entry and not result.video_id:
            self.db.release(entry["id"], result.error)
        return result

    def _produce(self, result: JobResult, entry: dict | None, run_id: str, folder: Path) -> None:
        video_format, spec = result.video_format, FORMATS[result.video_format]
        folder.mkdir(parents=True, exist_ok=True)
        history = self.db.history()

        topic, script = self._write(entry, video_format, history, result)
        result.title = script.title
        logger.info("%s title: %s", run_id, script.title)

        voices = self.settings.tts_voices
        voiceover = folder / "voiceover.mp3"
        words, voice = tts.synthesize(script.text, voices[len(history) % len(voices)], voiceover, self.settings)
        if voice == "gtts":
            result.warnings.append("Edge-TTS was unavailable; the fallback voice was used")
        duration = media_duration(voiceover)
        user_script = bool(entry and entry["entry_type"] == "script")
        quality.check_duration(duration, spec, user_script=user_script)

        caption_file = folder / "captions.ass"
        captions.write_captions(words, caption_file, spec.size, self.settings.caption_font,
                                self.settings.caption_words)
        shots = storyboard.plan_shots(words, duration, spec.shot_seconds)
        # Dry runs are not recorded, so they pick any style instead of the next one.
        style = len(history) if self.youtube else random.randrange(1000)  # noqa: S311
        clips, assets = self._pictures(shots, spec, folder / "clips", style, script.title, result)
        storyboard.add_motion(clips)

        final = folder / f"{run_id}.mp4"
        video_builder.build_video(
            clips, shots, spec.size, voiceover, caption_file, final,
            transition=self.settings.transition_seconds, workers=self.settings.render_workers,
            sound_effects=self.settings.sound_effects, music=video_builder.pick_music(self.settings.music_dir),
            music_volume_db=self.settings.music_volume_db)
        quality.check_video(final, spec, duration)
        result.path = str(final)
        thumbnail = self._thumbnail(final, script, folder, duration, result) if video_format == "long" else None
        description = full_description(script, words, clips)

        if not self.youtube:
            result.status = "rendered"
            (folder / "description.txt").write_text(f"{script.title}\n\n{description}\n", encoding="utf-8")
            return

        body = build_body(self.settings, script.title, description, script.tags, video_format == "short")
        result.video_id = self.youtube.upload(final, body)
        logger.info("%s uploaded: %s", run_id, result.video_id)
        result.status = ("pending_approval" if self.settings.approval_mode
                         else "scheduled" if "publishAt" in body["status"] else "published")
        # Recorded before anything else can fail, so an uploaded topic is never forgotten.
        self.db.record_video(
            run_id=run_id, video_format=video_format, topic=topic.title, title=script.title, script=script.text,
            description=description, tags=script.tags, youtube_video_id=result.video_id, category=topic.category,
            status=result.status, duration=duration, voice=voice, assets=assets,
            queue_id=entry["id"] if entry else None)
        self._after_upload(result, thumbnail)

    def _write(self, entry: dict | None, video_format: str, history: list[dict],
               result: JobResult) -> tuple[Topic, Script]:
        titles = [h["title"] for h in history]
        if entry and entry["entry_type"] == "script":
            script = self.scripts.describe(entry["content"])
            return Topic(script.title), script
        if entry:
            topic = Topic(entry["content"])
            if match := DuplicateIndex([h["topic"] for h in history]).match(topic.title):
                result.warnings.append(f"Your queued topic resembles an earlier video: {match[0]}")
        else:
            topic = self.topics.select(video_format)
        logger.info("Topic: %s [%s]", topic.title, topic.category or "manual")
        return topic, self.scripts.write(topic.title, video_format, titles, self.researcher.research(topic.title))

    def _pictures(self, shots: list[Shot], spec, folder: Path, seed: int, topic: str,
                  result: JobResult) -> tuple[list[Clip], list[str]]:
        if self.settings.draws_pictures:
            try:
                return storyboard.Illustrator(self.settings, self.ai, self.images).illustrate(
                    shots, spec, folder, seed, topic), []
            except AIError as exc:
                result.warnings.append(f"AI visuals failed, free footage was used: {exc}")
                logger.warning(result.warnings[-1])
        return self.visuals.fetch(shots, spec, folder)

    def _thumbnail(self, video: Path, script: Script, folder: Path, duration: float, result: JobResult) -> Path | None:
        if not self.settings.custom_thumbnails or not script.thumbnail_text:
            return None
        image = folder / "thumbnail.jpg"
        try:
            video_builder.build_thumbnail(video, script.thumbnail_text, self.settings.caption_font, image,
                                          min(1.0, duration / 2))
            return image
        except RuntimeError as exc:
            result.warnings.append("The thumbnail could not be rendered")
            logger.warning("Thumbnail failed: %s", exc)
            return None

    def _after_upload(self, result: JobResult, thumbnail: Path | None) -> None:
        """Extras. The video is already online, so problems here are warnings."""
        steps = []
        if thumbnail:
            steps.append(("Custom thumbnail", lambda: self.youtube.set_thumbnail(result.video_id, thumbnail)))
        if playlist := self.settings.playlist_for(result.video_format):
            steps.append(("Playlist", lambda: self.youtube.add_to_playlist(result.video_id, playlist)))
        for name, step in steps:
            try:
                step()
            except (HttpError, OSError, YouTubeAuthError) as exc:
                reason = f"HTTP {exc.resp.status}" if isinstance(exc, HttpError) else type(exc).__name__
                result.warnings.append(f"{name} was not set ({reason})")
                logger.warning("%s failed for %s: %s", name, result.video_id, exc)
