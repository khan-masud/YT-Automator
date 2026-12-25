"""Renders the final video.

Every scene is encoded once, with its captions, and the scenes are then joined without
re-encoding. Scenes render in parallel, and frame counts are exact, so audio and video
end together.
"""

from __future__ import annotations

import logging
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from yt_automator.captions import write_thumbnail_text
from yt_automator.media import ffmpeg
from yt_automator.models import Clip, Shot

logger = logging.getLogger(__name__)
FPS = 30
_ENCODER = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-profile:v", "high", "-pix_fmt", "yuv420p",
            "-color_range", "tv", "-g", str(FPS * 2), "-video_track_timescale", "15360")
MUSIC_SUFFIXES = {".mp3", ".m4a", ".wav", ".ogg", ".flac"}


def frame_plan(shots: list[Shot]) -> tuple[list[int], list[int]]:
    """Start frame and frame count of every shot, without accumulating rounding errors."""
    edges = [round(s.start * FPS) for s in shots] + [round(shots[-1].end * FPS)]
    return edges[:-1], [b - a for a, b in pairwise(edges)]


def _input(clip: Clip) -> list[str]:
    return ["-stream_loop", "-1", "-i", clip.path] if clip.kind == "video" else ["-i", clip.path]


def _camera(move: str, frames: int) -> str:
    """zoompan expressions. ``p`` runs from 0 to 1 over the shot; pans need zoom as headroom."""
    p = f"min(on/{max(frames, 1)},1)"
    centre_x, centre_y = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    zoom, x, y = {
        "push_in": (f"1+0.16*{p}", centre_x, centre_y),
        "pull_out": (f"1.18-0.16*{p}", centre_x, centre_y),
        "pan_right": ("1.15", f"(iw-iw/zoom)*{p}", centre_y),
        "pan_left": ("1.15", f"(iw-iw/zoom)*(1-{p})", centre_y),
        "tilt_up": ("1.15", centre_x, f"(ih-ih/zoom)*(1-{p})"),
        "tilt_down": ("1.15", centre_x, f"(ih-ih/zoom)*{p}"),
    }[move]
    return f"z='{zoom}':x='{x}':y='{y}'"


def _filter(clip: Clip, size: tuple[int, int], frames: int, tag: str) -> str:
    """Fills the frame by cropping, never by stretching."""
    w, h = size
    camera = _camera("push_in" if clip.fit else clip.move, frames)
    if clip.fit:
        w2, h2 = w * 2, h * 2
        # The blur is made small and scaled up, which is fast and looks the same.
        return (f"split[back{tag}][front{tag}];[back{tag}]scale={w // 4}:{h // 4}:force_original_aspect_ratio=increase:"
                f"out_range=tv,crop={w // 4}:{h // 4},gblur=sigma=12,eq=brightness=-0.15,scale={w2}:{h2}[soft{tag}];"
                f"[front{tag}]scale={w2}:{h2}:force_original_aspect_ratio=decrease:out_range=tv[sharp{tag}];"
                f"[soft{tag}][sharp{tag}]overlay=(W-w)/2:(H-h)*0.38,"
                f"zoompan={camera}:d={frames + FPS}:s={w}x{h}:fps={FPS},"
                f"setsar=1,format=yuv420p,settb=1/{FPS}")
    tail = f"setsar=1,fps={FPS},format=yuv420p,settb=1/{FPS}"
    if clip.kind == "video":
        return (f"scale={w}:{h}:force_original_aspect_ratio=increase:out_range=tv,crop={w}:{h},{tail}")
    # Zooming a double-size picture hides the rounding jitter of zoompan.
    return (f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase:out_range=tv,crop={w * 2}:{h * 2},"
            f"zoompan={camera}:d={frames + FPS}:s={w}x{h}:fps={FPS},{tail}")


def _render_scene(clip: Clip, previous: Clip | None, previous_frames: int, frames: int, start_frame: int,
                  size: tuple[int, int], captions: Path, fade_frames: int, out: Path) -> None:
    fade = min(fade_frames, frames // 2) if previous and clip.transition else 0
    inputs = _input(clip)
    graph = f"[0:v]{_filter(clip, size, frames, 'a')},trim=end_frame={frames},setpts=PTS-STARTPTS[cur];"
    if previous and fade:
        # The previous scene keeps moving while it fades out.
        inputs += _input(previous)
        graph += (f"[1:v]{_filter(previous, size, previous_frames, 'b')},"
                  f"trim=start_frame={previous_frames}:end_frame={previous_frames + fade},setpts=PTS-STARTPTS[old];"
                  f"[old][cur]xfade=transition={clip.transition}:duration={fade / FPS:.6f}:offset=0[mix];")
    else:
        graph += "[cur]null[mix];"
    offset = start_frame / FPS
    graph += (f"[mix]setpts=PTS+{offset:.6f}/TB,subtitles=filename={captions.name},"
              f"setpts=PTS-STARTPTS[v]")
    ffmpeg(*inputs, "-filter_complex", graph, "-map", "[v]", "-an", "-frames:v", str(frames), *_ENCODER,
           str(out.resolve()), cwd=captions.parent)


WHOOSH_PEAK = 0.18


def make_whoosh(out: Path) -> None:
    """Synthesised from filtered noise, so there is no sample licence to respect."""
    ffmpeg("-f", "lavfi", "-i", "anoisesrc=color=pink:duration=0.5:sample_rate=48000:amplitude=0.5:seed=7", "-af",
           f"highpass=f=500,lowpass=f=5000,afade=t=in:d={WHOOSH_PEAK}:curve=exp,"
           f"afade=t=out:st={WHOOSH_PEAK}:d=0.32:curve=exp,volume=-9dB,aformat=channel_layouts=stereo",
           str(out.resolve()))


def pick_music(folder: Path) -> Path | None:
    tracks = sorted(p for p in folder.glob("*") if p.suffix.lower() in MUSIC_SUFFIXES) if folder.is_dir() else []
    return random.choice(tracks) if tracks else None  # noqa: S311


def build_video(clips: list[Clip], shots: list[Shot], size: tuple[int, int], voice: Path, captions: Path, out: Path,
                *, transition: float = 0.2, workers: int = 2, sound_effects: bool = True, music: Path | None = None,
                music_volume_db: float = -22.0) -> None:
    clips = [replace(c, path=str(Path(c.path).resolve())) for c in clips]
    folder = out.parent / "scenes"
    folder.mkdir(parents=True, exist_ok=True)
    duration = shots[-1].end
    starts, plan = frame_plan(shots)
    paths = [folder / f"scene_{i:03d}.mp4" for i in range(len(clips))]

    def render(i: int) -> None:
        _render_scene(clips[i], clips[i - 1] if i else None, plan[i - 1] if i else 0, plan[i], starts[i],
                      size, captions, round(transition * FPS), paths[i])

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(render, range(len(clips))))

    concat = folder / "concat.txt"
    concat.write_text("".join(f"file '{p.name}'\n" for p in paths), encoding="utf-8")
    args = ["-f", "concat", "-safe", "0", "-i", str(concat.resolve()), "-i", str(voice.resolve())]
    chains = ["[1:a]aresample=48000,asplit=2[voice][key]"]
    layers = ["[voice]"]
    if music:
        args += ["-stream_loop", "-1", "-i", str(music.resolve())]
        # Music drops further whenever the voice is speaking.
        chains += [f"[2:a]aresample=48000,volume={music_volume_db}dB,"
                   f"afade=t=out:st={max(0, duration - 2):.3f}:d=2[bed]",
                   "[bed][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[ducked]"]
        layers.append("[ducked]")
    else:
        chains.append("[key]anullsink")
    hits = [starts[i] / FPS for i, c in enumerate(clips) if i and c.transition] if sound_effects else []
    if hits:
        whoosh = folder / "whoosh.wav"
        make_whoosh(whoosh)
        args += ["-i", str(whoosh.resolve())]
        source = 3 if music else 2
        chains.append(f"[{source}:a]asplit={len(hits)}" + "".join(f"[w{i}]" for i in range(len(hits))))
        for i, at in enumerate(hits):
            # The sound peaks on the cut, so it has to start before it.
            chains.append(f"[w{i}]adelay={max(0, round((at - WHOOSH_PEAK) * 1000))}:all=1[h{i}]")
            layers.append(f"[h{i}]")
    # -14 LUFS is the loudness that YouTube normalises to.
    chains.append(f"{''.join(layers)}amix=inputs={len(layers)}:duration=first:normalize=0,"
                  "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,apad[a]")
    graph = ";".join(chains)
    ffmpeg(*args, "-filter_complex", graph, "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
           "-b:a", "192k", "-t", f"{sum(plan) / FPS:.6f}", "-movflags", "+faststart", str(out.resolve()))


def build_thumbnail(video: Path, text: str, font: str, out: Path, at: float) -> None:
    """A 1280x720 frame, darkened, with a few large words. YouTube accepts at most 2 MB."""
    size = (1280, 720)
    captions = out.parent / "thumbnail.ass"
    write_thumbnail_text(text, captions, size, font)
    # Captions sit in the lowest part of the frame; the crop keeps them out of the thumbnail.
    ffmpeg("-ss", f"{at:.3f}", "-i", str(video.resolve()), "-vf",
           "crop=iw*0.84:ih*0.84:iw*0.08:0,scale=1280:720,setsar=1,eq=brightness=-0.12:saturation=1.25,"
           f"setpts=PTS-STARTPTS,subtitles=filename={captions.name}",
           "-frames:v", "1", "-update", "1", "-q:v", "3", str(out.resolve()), cwd=captions.parent)
