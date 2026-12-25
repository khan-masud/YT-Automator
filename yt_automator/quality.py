"""Last checks on a rendered file before it may be uploaded."""

from __future__ import annotations

import re
from pathlib import Path

from yt_automator.config import FormatSpec
from yt_automator.errors import QualityError
from yt_automator.media import probe, run

YOUTUBE_SHORT_LIMIT = 180.0


def check_duration(duration: float, spec: FormatSpec, *, user_script: bool) -> None:
    """Runs before rendering. Scripts written by the user only have to respect YouTube's limit."""
    low = 3.0 if user_script else spec.min_seconds
    high = spec.max_seconds
    if user_script:
        high = YOUTUBE_SHORT_LIMIT if spec.name == "short" else 3600.0
    if not low <= duration <= high:
        raise QualityError(f"The voiceover lasts {duration:.0f}s; allowed is {low:.0f}-{high:.0f}s")


def check_video(path: Path, spec: FormatSpec, expected_duration: float) -> None:
    problems = []
    info = probe(path)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if not video or not audio:
        raise QualityError("The rendered file lacks a video or audio stream")
    if (video["width"], video["height"]) != spec.size:
        problems.append(f"resolution is {video['width']}x{video['height']}")
    if video["pix_fmt"] != "yuv420p":
        problems.append(f"pixel format is {video['pix_fmt']}")
    for name, stream in (("video", video), ("audio", audio)):
        if abs(float(stream["duration"]) - expected_duration) > 0.5:
            problems.append(f"{name} lasts {float(stream['duration']):.1f}s instead of {expected_duration:.1f}s")

    log = run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:a:0", "-af", "volumedetect",
               "-f", "null", "-"]).stderr
    volume = re.search(r"mean_volume: (-?[\d.]+|-inf) dB", log)
    if not volume or float(volume[1]) < -45:
        problems.append("the audio is silent")
    if problems:
        raise QualityError("Rendered video rejected: " + "; ".join(problems))
