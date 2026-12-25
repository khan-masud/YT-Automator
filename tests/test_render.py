"""Renders real files with FFmpeg."""

import subprocess

import pytest
from conftest import words_for

from yt_automator import captions, quality, video_builder
from yt_automator.config import FORMATS, FormatSpec
from yt_automator.errors import QualityError
from yt_automator.media import probe
from yt_automator.models import Clip, Shot, Word
from yt_automator.tts import estimate_words, restore_text

SMALL = FormatSpec("short", (270, 480), "portrait", 1.0, "9:16", 1, 9, 1, 60)


def pixel(path, at, x, y):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(path), "-frames:v", "1", "-vf",
                          f"crop=2:2:{x}:{y}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True,
                         check=True).stdout
    return tuple(raw[:3])


def test_mixed_sources_render_to_exact_length(tmp_path, make_media):
    shots = [Shot(0, 1.013, "a"), Shot(1.013, 2.2, "b"), Shot(2.2, 3.1, "c"), Shot(3.1, 4.37, "d")]
    clips = [
        Clip(str(make_media("a.mp4", "testsrc2=s=640x360:r=25:d=0.5", "-pix_fmt", "yuv420p10le")), "video"),
        Clip(str(make_media("b.jpg", "color=red:s=640x360", "-frames:v", "1")), "image", move="pan_left"),
        Clip(str(make_media("c.mp4", "color=blue:s=300x500:r=60:d=2", "-pix_fmt", "yuv444p")), "video",
             transition="smoothleft"),
        Clip(str(make_media("d.png", "color=green:s=200x200", "-frames:v", "1")), "image", move="tilt_up",
             transition="zoomin"),
    ]
    voice = make_media("v.mp3", "sine=frequency=300:duration=4.37")
    music = make_media("m.mp3", "sine=frequency=100:duration=1")
    ass = tmp_path / "captions.ass"
    captions.write_captions(words_for("one two three four five six seven", 0.6), ass, SMALL.size, "Montserrat", 3)
    out = tmp_path / "out.mp4"
    video_builder.build_video(clips, shots, SMALL.size, voice, ass, out, music=music, workers=2)
    quality.check_video(out, SMALL, 4.37)
    video = next(s for s in probe(out)["streams"] if s["codec_type"] == "video")
    assert int(video["nb_frames"]) == round(4.37 * 30)
    red, _, blue = pixel(out, 1.6, 10, 10)
    assert red > 200 and blue < 60
    red, _, blue = pixel(out, 2.8, 10, 10)
    assert blue > 200 and red < 60


def test_photo_is_cropped_not_stretched(tmp_path, make_media):
    circle = "color=black:s=640x360,format=rgb24,geq=r='if(lt(hypot(X-320,Y-180),60),255,0)':g=0:b=0"
    clip = Clip(str(make_media("c.png", circle, "-frames:v", "1")), "image")
    voice = make_media("v.mp3", "sine=duration=1")
    ass = tmp_path / "captions.ass"
    captions.write_captions([Word("x", 5, 1)], ass, SMALL.size, "Montserrat", 3)
    out = tmp_path / "o.mp4"
    video_builder.build_video([clip], [Shot(0, 1, "x")], SMALL.size, voice, ass, out)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-frames:v", "1", "-pix_fmt", "gray", "-f",
                          "rawvideo", "-"], capture_output=True, check=True).stdout
    w, h = SMALL.size
    across = sum(raw[h // 2 * w + x] > 50 for x in range(w))
    down = sum(raw[y * w + w // 2] > 50 for y in range(h))
    assert across > 50 and abs(across - down) <= 6


def test_quality_gate_rejects_silence_and_wrong_size(tmp_path, make_media):
    silent = make_media("s.mp4", "color=red:s=270x480:d=2", "-f", "lavfi", "-t", "2", "-i", "anullsrc", "-pix_fmt",
                        "yuv420p")
    with pytest.raises(QualityError, match="silent"):
        quality.check_video(silent, SMALL, 2)
    with pytest.raises(QualityError, match="resolution"):
        quality.check_video(silent, FORMATS["short"], 2)
    with pytest.raises(QualityError):
        quality.check_duration(200, FORMATS["short"], user_script=True)


def test_captions_highlight_each_word_and_escape_markup(tmp_path):
    out = tmp_path / "c.ass"
    captions.write_captions([Word("{\\b1}hey", 0, 0.3), Word("you.", 0.3, 0.3), Word("Next", 0.6, 0.3)], out,
                            (1920, 1080), "F", 3)
    events = [line for line in out.read_text().splitlines() if line.startswith("Dialogue")]
    assert len(events) == 3 and "{\\b1}" not in out.read_text()
    assert "Next" not in events[1]  # a sentence end closes the caption
    assert captions.ass_time(3661.239) == "1:01:01.24"


def test_word_timing_helpers():
    words = estimate_words("Hi. extraordinary", 3)
    assert words[-1].end == pytest.approx(3) and words[1].duration > words[0].duration
    fixed = restore_text([Word("Hello", 0, 1), Word("world", 1, 1)], "Hello, world!")
    assert [w.text for w in fixed] == ["Hello,", "world!"]


def test_thumbnail(tmp_path, make_media):
    video = make_media("v.mp4", "testsrc2=s=1920x1080:d=2", "-pix_fmt", "yuv420p")
    out = tmp_path / "t.jpg"
    video_builder.build_thumbnail(video, "Lost city", "Montserrat ExtraBold", out, 1)
    stream = probe(out)["streams"][0]
    assert (stream["width"], stream["height"]) == (1280, 720) and out.stat().st_size < 2_000_000
