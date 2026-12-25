"""Voiceover: Edge-TTS with real word timing, and gTTS as a fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from difflib import SequenceMatcher
from pathlib import Path

import edge_tts
from gtts import gTTS

from yt_automator.config import Settings
from yt_automator.media import media_duration
from yt_automator.models import Word

logger = logging.getLogger(__name__)
_TICKS = 10_000_000
_ATTEMPTS = 3


async def _edge(text: str, voice: str, rate: str, out: Path) -> list[Word]:
    # edge-tts defaults to sentence timing, which is too coarse for captions.
    stream = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary").stream()
    words: list[Word] = []
    with out.open("wb") as fh:
        async for chunk in stream:
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append(Word(chunk["text"], chunk["offset"] / _TICKS, chunk["duration"] / _TICKS))
    return words


def estimate_words(text: str, duration: float) -> list[Word]:
    """Approximate timing for engines without word events: longer words and pauses take longer."""
    tokens = text.split()
    weights = [len(t) + 2 + (4 if t[-1] in ".!?।" else 2 if t[-1] in ",;:" else 0) for t in tokens]
    total = sum(weights) or 1
    words, clock = [], 0.0
    for token, weight in zip(tokens, weights, strict=True):
        length = duration * weight / total
        words.append(Word(token, clock, length))
        clock += length
    return words


def restore_text(words: list[Word], text: str) -> list[Word]:
    """Puts back the punctuation that Edge-TTS drops from its word events."""
    def bare(value: str) -> str:
        return "".join(c for c in value.lower() if c.isalnum())

    tokens = text.split()
    matcher = SequenceMatcher(None, [bare(w.text) for w in words], [bare(t) for t in tokens], autojunk=False)
    for block in matcher.get_matching_blocks():
        for i in range(block.size):
            words[block.a + i].text = tokens[block.b + i]
    return words


def synthesize(text: str, voice: str, out: Path, settings: Settings) -> tuple[list[Word], str]:
    """Writes the voiceover. Returns the word timing and the voice that was actually used."""
    error: Exception | None = None
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            words = asyncio.run(_edge(text, voice, settings.tts_rate, out))
            return restore_text(words, text) or estimate_words(text, media_duration(out)), voice
        except Exception as exc:  # edge-tts surfaces many unrelated network exception types
            error = exc
            logger.warning("Edge-TTS attempt %d/%d failed: %s", attempt, _ATTEMPTS, type(exc).__name__)
            if attempt < _ATTEMPTS:
                time.sleep(3 * attempt)
    if not settings.tts_fallback:
        raise RuntimeError(f"Edge-TTS failed and TTS_FALLBACK is off: {error}") from error
    logger.warning("Using the gTTS fallback voice")
    gTTS(text=text, lang=settings.tts_fallback_lang).save(str(out))
    return estimate_words(text, media_duration(out)), "gtts"
