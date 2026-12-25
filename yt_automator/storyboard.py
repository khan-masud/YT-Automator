"""Plans which picture is on screen for each phrase, and how it moves."""

from __future__ import annotations

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel

from yt_automator.ai_client import AIClient
from yt_automator.config import FormatSpec, Settings
from yt_automator.errors import AIError, QualityError
from yt_automator.images import ImageClient
from yt_automator.models import Clip, Shot, Word
from yt_automator.topics import keywords

logger = logging.getLogger(__name__)

# Clearly stylised looks: they suit explainers and cannot be mistaken for real footage.
DEFAULT_STYLES = (
    "stylised 3D animated film still, soft rounded shapes, dramatic rim light, rich saturated colours",
    "bold graphic novel panel, heavy black ink, halftone shading, limited palette of teal, orange and cream",
    "layered paper-cut diorama, visible paper texture, deep shadows between layers, warm studio light",
    "painterly concept art, visible brush strokes, strong silhouettes, moody atmospheric light",
    "retro mid-century science illustration, grainy print texture, flat shapes, muted primary colours",
)
MOVES = ("push_in", "pan_right", "pull_out", "tilt_up", "pan_left", "tilt_down")
TRANSITIONS = ("smoothleft", "zoomin", "smoothup", "fade")


class Scene(BaseModel):
    subject: str
    picture: str


class Storyboard(BaseModel):
    scenes: list[Scene]


def overused_subjects(scenes: list[Scene], topic: str) -> list[str]:
    """Things that are the subject of more than a third of the pictures, which makes a video look repetitive.

    The topic itself is allowed: a video about hands may show hands.
    """
    counts = Counter(word for scene in scenes for word in keywords(scene.subject))
    own = keywords(topic)
    return [word for word, n in counts.items() if word not in own and n > max(2, len(scenes) / 3)]


def plan_shots(words: list[Word], duration: float, target: float) -> list[Shot]:
    """Cuts on phrase ends near the target length, so pictures change with the narration.

    The first two shots are shorter, because most viewers decide there.
    """
    if not words:
        raise QualityError("The voiceover has no word timing")
    groups: list[list[Word]] = [[]]
    for i, word in enumerate(words):
        groups[-1].append(word)
        if i + 1 == len(words):
            break
        following = words[i + 1]
        start = groups[-1][0].start
        length = following.start - start
        with_next = (words[i + 2].start if i + 2 < len(words) else duration) - start
        goal = target * 0.75 if len(groups) <= 2 else target
        phrase_end = word.text[-1:] in ".!?।,;:\u2014" or following.start - word.end > 0.25
        if with_next > goal * 1.3 or (length >= goal * 0.6 and phrase_end):
            groups.append([])
    if len(groups) > 1 and duration - groups[-1][0].start < target * 0.4:
        tail = groups.pop()
        groups[-1] += tail
    starts = [0.0] + [g[0].start for g in groups[1:]]
    ends = [*starts[1:], duration]
    return [Shot(s, e, " ".join(w.text for w in g)) for s, e, g in zip(starts, ends, groups, strict=True)]


def add_motion(clips: list[Clip]) -> None:
    """Varies camera moves. Marks a transition at every third change of picture; the rest are hard cuts."""
    changes = 0
    for i, clip in enumerate(clips):
        clip.move = MOVES[i % len(MOVES)]
        clip.transition = ""
        if i and clip.path != clips[i - 1].path:
            changes += 1
            if changes % 3 == 0:
                clip.transition = TRANSITIONS[changes // 3 % len(TRANSITIONS)]


class Illustrator:
    """Draws one consistent set of pictures for a video."""

    def __init__(self, settings: Settings, ai: AIClient, images: ImageClient):
        self.settings, self.ai, self.images = settings, ai, images

    def illustrate(self, shots: list[Shot], spec: FormatSpec, folder: Path, seed: int, topic: str) -> list[Clip]:
        """Returns one clip per shot. Neighbouring shots may share a picture with another camera move."""
        folder.mkdir(parents=True, exist_ok=True)
        count = min(self.settings.image_budget(spec.name), len(shots))
        # The opening shots get a picture each, because most viewers decide there. Later shots share.
        head = count // 3
        owner = [i if i < head else head + (i - head) * (count - head) // (len(shots) - head)
                 for i in range(len(shots))]
        texts = [" ".join(s.text for s, o in zip(shots, owner, strict=True) if o == n) for n in range(count)]
        styles = self.settings.visual_styles or DEFAULT_STYLES
        style = styles[seed % len(styles)]
        board = self._storyboard(texts, style, topic)
        logger.info("Drawing %d pictures in style: %s", count, style)

        def draw(n: int) -> str | None:
            prompt = (f"{board.scenes[n].picture}\n\nMain subject: {board.scenes[n].subject}.\nArt style: {style}.\n"
                      f"Composition: {spec.aspect_ratio} frame, one clear focal point in "
                      "the upper two thirds, simple lower third. "
                      "No text, letters, numbers, logos, borders or watermarks.")
            path = folder / f"picture_{n:02d}.png"
            try:
                path.write_bytes(self.images.generate(prompt, spec.aspect_ratio))
                return str(path)
            except AIError as exc:
                logger.warning("Picture %d/%d failed: %s", n + 1, count, exc)
                return None

        # The first picture is drawn alone: a wrong token then costs one request, not all of them.
        first = draw(0)
        if first is None:
            raise AIError("The first picture failed, so AI visuals are not available for this video")
        with ThreadPoolExecutor(max_workers=3) as pool:
            pictures = [first, *pool.map(draw, range(1, count))]
        drawn = [p for p in pictures if p]
        if len(drawn) < count * 0.6:
            raise AIError(f"Only {len(drawn)} of {count} pictures were drawn")
        for n in range(1, count):
            pictures[n] = pictures[n] or pictures[n - 1]
        return [Clip(str(pictures[o]), "image") for o in owner]

    def _storyboard(self, texts: list[str], style: str, topic: str) -> Storyboard:
        numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
        prompt = f"""\
You are the art director of an illustrated explainer video titled "{topic}". Art style: {style}.
For each of the {len(texts)} numbered narration parts, give:
- subject: the one thing the viewer sees first, in 2 to 5 words
- picture: a description of the picture in English in 25 to 45 words

Rules:
- viewers must recognise the topic with the sound off: show the literal thing, action, person or place that the part
  names. Everyday things look like themselves
- picture 1 shows the topic of the whole video itself, very large, in a strange situation or visible contradiction
- every picture has a different setting and shows a different moment or detail
- apart from the topic itself, the same object, symbol or metaphor may appear in at most two
  pictures. Do not fall back on DNA strands, glowing brains, globes, gears or clocks
- show people often: faces with a clear emotion, hands doing something, a body reacting
- vary the shot size: extreme close-up, wide, top-down, cutaway view, over-the-shoulder
- vary the background colour and the time of day from picture to picture
- only when a part names nothing visible, use one physical metaphor
- never depict identifiable real people, brands, gore or written text

NARRATION PARTS:
{numbered}"""
        complete, request = None, prompt
        for _ in range(3):
            board = self.ai.generate(request, Storyboard, writer=True)
            board.scenes = board.scenes[:len(texts)]
            if len(board.scenes) < len(texts):
                logger.warning("The storyboard has %d of %d scenes; asking again", len(board.scenes), len(texts))
                continue
            complete = board
            overused = overused_subjects(board.scenes, topic)
            if not overused:
                return board
            logger.warning("The storyboard repeats: %s", ", ".join(overused))
            request = (f"{prompt}\n\nYour previous storyboard showed these again and again: {', '.join(overused)}. "
                       "Replace most of them with other subjects.")
        if complete is None:
            raise AIError("The model did not return a complete storyboard")
        return complete  # some repetition is better than no pictures
