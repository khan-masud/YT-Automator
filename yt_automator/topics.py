"""Topic selection that stays varied and never repeats a published topic."""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Callable

from pydantic import BaseModel

from yt_automator.ai_client import AIClient
from yt_automator.config import Settings
from yt_automator.database import Database
from yt_automator.errors import NoUniqueTopicError
from yt_automator.models import Topic

logger = logging.getLogger(__name__)

SIMILARITY_THRESHOLD = 0.6
CANDIDATES_PER_ROUND = 15
MAX_ROUNDS = 3
_RECENT = 12  # window in which an opening phrase may not dominate
_MAX_SAME_OPENING = 2

_STOP_WORDS = frozenset("""
a about after all an and any are as at be because been before but by can did do does during each every for from
get has have how if in into is it its just more most never not of on or our out over real reason so some such than
that the their them then there these they this those through to under until up very was were what when where which
while who why will with without you your actually ancient automatically complete explained fascinating hidden
history incredible mystery really science secret secretly story surprising technically truth
""".split())


class TopicIdea(BaseModel):
    title: str
    category: str


class TopicIdeas(BaseModel):
    topics: list[TopicIdea]


class DuplicateIndexes(BaseModel):
    duplicate_indexes: list[int]


def _stem(word: str) -> str:
    for suffix in ("ies", "ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def keywords(text: str) -> frozenset[str]:
    """Subject words of a title. Combining marks are kept so Bangla words stay whole."""
    words = re.findall(r"[\w\u0900-\u0dff]+", text.lower().replace("'s", "").replace("\u2019s", ""))
    return frozenset(_stem(w) for w in words if w not in _STOP_WORDS and (len(w) > 2 or w.isdigit()))


def opening(text: str) -> str:
    return " ".join(re.findall(r"[\w\u0900-\u0dff]+", text.lower())[:2])


class DuplicateIndex:
    """Compares subjects, not sentence templates.

    Words are weighted by rarity across the published topics. "The Hidden X That Secretly
    Shaped Y" therefore no longer matches every other title built the same way.
    """

    def __init__(self, past: list[str]):
        self.past = [(p, keywords(p)) for p in past]
        self.frequency = Counter(w for _, words in self.past for w in words)

    def _weight(self, word: str) -> float:
        # A word used once so far weighs as much as a new one; otherwise shared words would count less.
        return 1 / (1 + math.log1p(max(self.frequency[word] - 1, 0)))

    def match(self, title: str) -> tuple[str, float] | None:
        """The most similar past topic at or above the threshold."""
        words = keywords(title)
        best: tuple[str, float] | None = None
        for past, past_words in self.past:
            if title.strip().lower() == past.strip().lower():
                return past, 1.0
            shared = words & past_words
            if len(shared) < 2 and shared != words and shared != past_words:
                continue
            smaller = min(sum(map(self._weight, words)), sum(map(self._weight, past_words)))
            score = sum(map(self._weight, shared)) / smaller if smaller else 0.0
            if score >= SIMILARITY_THRESHOLD and (best is None or score > best[1]):
                best = (past, score)
        return best

    def add(self, title: str) -> None:
        words = keywords(title)
        self.past.append((title, words))
        self.frequency.update(words)


def pick_categories(categories: tuple[str, ...], history: list[dict], count: int = 3) -> list[str]:
    """Least recently used categories first. ``history`` is newest first."""
    last_used = {}
    for age, row in enumerate(history):
        last_used.setdefault(row["category"], age)
    return sorted(categories, key=lambda c: -last_used.get(c, len(history) + 1))[:count]


class TopicSelector:
    def __init__(self, settings: Settings, db: Database, ai: AIClient, popular: Callable[[], list[str]] = list):
        self.settings, self.db, self.ai, self.popular = settings, db, ai, popular

    def select(self, video_format: str) -> Topic:
        """Returns a new topic. Raises NoUniqueTopicError instead of reusing an old one."""
        history = self.db.history()
        # Both formats share one history, so a long video never repeats a Short.
        index = DuplicateIndex([t for h in history for t in (h["topic"], h["title"])])
        same_format = [h for h in history if h["video_format"] == video_format]
        openings = Counter(opening(h["topic"]) for h in same_format[:_RECENT])
        overused = {o for o, n in openings.items() if n >= _MAX_SAME_OPENING}
        categories = pick_categories(self.settings.categories, history, 3 * MAX_ROUNDS)
        rejected: list[str] = []
        popular = self.popular()

        for round_no in range(MAX_ROUNDS):
            wanted = categories[round_no * 3 : round_no * 3 + 3] or categories[:3]
            prompt = self._prompt(video_format, wanted, history, overused, rejected, popular)
            ideas = self.ai.generate(prompt, TopicIdeas, temperature=1.2).topics
            fresh = []
            for idea in ideas:
                title = " ".join(idea.title.split()).strip("\"'#* ")
                if not 10 <= len(title) <= 160:
                    continue
                if opening(title) in overused:
                    logger.info("Rejected overused phrasing: %s", title)
                elif found := index.match(title):
                    logger.info("Rejected duplicate (%.0f%%): '%s' ~ '%s'", found[1] * 100, title, found[0])
                else:
                    category = idea.category if idea.category in self.settings.categories else wanted[0]
                    fresh.append(Topic(title, category))
                    continue
                rejected.append(title)
            fresh = self._drop_semantic_duplicates(fresh, history)
            if fresh:
                return self._prefer_rotation(fresh, wanted)
            logger.warning("Topic round %d/%d produced nothing new", round_no + 1, MAX_ROUNDS)
        raise NoUniqueTopicError(
            f"No unique {video_format} topic after {MAX_ROUNDS} rounds. Widen CHANNEL_NICHE or TOPIC_CATEGORIES.")

    @staticmethod
    def _prefer_rotation(topics: list[Topic], wanted: list[str]) -> Topic:
        return min(topics, key=lambda t: wanted.index(t.category) if t.category in wanted else len(wanted))

    def _prompt(self, video_format: str, categories: list[str], history: list[dict],
                overused: set[str], rejected: list[str], popular: list[str]) -> str:
        scope = ("one surprising fact that fits in under 60 seconds" if video_format == "short"
                 else "a broader subject that supports a 5-minute explanation with several distinct points")
        lines = [
            f"Suggest {CANDIDATES_PER_ROUND} YouTube video topics.",
            f"Channel niche: {self.settings.niche}",
            f"Write the topics in {self.settings.language}.",
            f"Each topic is {scope}.",
            f"Spread them evenly over these categories and copy the category name exactly: {'; '.join(categories)}",
            "Every topic must be about a different, concrete, verifiable subject.",
            "Use plain, specific wording under 90 characters. Vary the sentence structure; do not reuse a template.",
            "Avoid the words 'hidden', 'secret' and 'secretly'.",
        ]
        if overused:
            lines.append("Do not start any topic with: " + "; ".join(sorted(overused)))
        best = sorted((h for h in history if h["video_format"] == video_format and h["views"]),
                      key=lambda h: -h["views"])[:5]
        if best:
            lines.append("Viewers liked these most. Learn from their appeal, but do not repeat their subjects:")
            lines += [f"- {h['title']} ({h['views']} views)" for h in best]
        if popular:
            lines.append("People read about these today. If one leads naturally to a timeless, educational topic in "
                         "the categories above, prefer it. Ignore celebrities, deaths, politics and entertainment: "
                         + "; ".join(popular))
        covered = [h["topic"] for h in history[:300]] + rejected
        if covered:
            lines.append("Already covered. Do not suggest the same subject, even reworded:")
            lines += [f"- {t}" for t in dict.fromkeys(covered)]
        return "\n".join(lines)

    def _drop_semantic_duplicates(self, topics: list[Topic], history: list[dict]) -> list[Topic]:
        """Asks the model about rewordings that share no keywords with the original."""
        if not topics or not history:
            return topics
        prompt = "\n".join([
            "List the indexes of the NEW topics that explain the same core fact as any PUBLISHED topic.",
            "A shared broad field is not a duplicate. Return an empty list if there are none.",
            "PUBLISHED:", *(f"- {h['topic']}" for h in history[:400]),
            "NEW:", *(f"{i}: {t.title}" for i, t in enumerate(topics)),
        ])
        duplicates = set(self.ai.generate(prompt, DuplicateIndexes, temperature=0).duplicate_indexes)
        return [t for i, t in enumerate(topics) if i not in duplicates]
