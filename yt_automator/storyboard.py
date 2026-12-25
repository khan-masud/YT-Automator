"""Plans which picture is on screen for each phrase, and how it moves."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel

from yt_automator.ai_client import AIClient
from yt_automator.config import FormatSpec, Settings
from yt_automator.errors import AIError, QualityError
from yt_automator.images import ImageClient
from yt_automator.models import Clip, Shot, Word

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


class Storyboard(BaseModel):
    recurring_subject: str
    scenes: list[str]


def plan_shots(words: list[Word], duration: float, target: float) -> list[Shot]:
    """Cuts on phrase ends near the target length, so pictures change with the narration."""
    if not words:
        raise QualityError("The voiceover has no word timing")
    groups: list[list[Word]] = [[]]
    for i, word in enumerate(words):
        groups[-1].append(word)
        if i + 1 == len(words):
            break
        following = words[i + 1]
        length = following.start - groups[-1][0].start
        phrase_end = word.text[-1:] in ".!?।,;:\u2014" or following.start - word.end > 0.25
        if length >= target * 1.4 or (length >= target * 0.6 and phrase_end):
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

    def illustrate(self, shots: list[Shot], spec: FormatSpec, folder: Path, seed: int) -> list[Clip]:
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
        board = self._storyboard(texts, style)
        logger.info("Drawing %d pictures in style: %s", count, style)

        def draw(n: int) -> str | None:
            prompt = (f"{board.scenes[n]}\n\nArt style: {style}.\nRecurring subject, keep identical: "
                      f"{board.recurring_subject}\nComposition: {spec.aspect_ratio} frame, one clear focal point in "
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

    def _storyboard(self, texts: list[str], style: str) -> Storyboard:
        numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
        prompt = f"""\
You are the art director of an illustrated explainer video. Art style: {style}.
For each of the {len(texts)} numbered narration parts, describe one picture in English in 25 to 45 words.

- show the specific thing, action or consequence in that part, not a generic mood
- picture 1 must stop a scrolling viewer: an extreme scale, a strange situation or a visible contradiction
- vary the shot size: extreme close-up, wide, top-down, cutaway view, over-the-shoulder
- when the idea is abstract, use one physical visual metaphor
- never depict identifiable real people, brands, gore or written text
- recurring_subject: a short, exact description of one character or object that may appear in several pictures

NARRATION PARTS:
{numbered}"""
        for _ in range(2):
            board = self.ai.generate(prompt, Storyboard, writer=True)
            if len(board.scenes) >= len(texts):
                return board
            logger.warning("The storyboard has %d of %d scenes; asking again", len(board.scenes), len(texts))
        raise AIError("The model did not return a complete storyboard")
