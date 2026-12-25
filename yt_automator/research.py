"""Facts and popular subjects from Wikipedia. Free, and no key is needed."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import requests
from pydantic import BaseModel

from yt_automator.ai_client import AIClient

logger = logging.getLogger(__name__)
API = "https://en.wikipedia.org/w/api.php"
MAX_CHARS = 7_000


@dataclass
class Source:
    title: str
    text: str

    @property
    def url(self) -> str:
        return "https://en.wikipedia.org/wiki/" + quote(self.title.replace(" ", "_"))


class SearchTerms(BaseModel):
    article_titles: list[str]


class RelevantSources(BaseModel):
    relevant_indexes: list[int]


class Researcher:
    def __init__(self, ai: AIClient, session: requests.Session):
        self.ai, self.session = ai, session

    def research(self, topic: str) -> list[Source]:
        """Up to three articles about the topic. An empty list if Wikipedia cannot be reached."""
        terms = self.ai.generate(
            "Name the 3 English Wikipedia articles that best document this video topic, most specific first. "
            f"Give article titles only.\n\nTOPIC: {topic}", SearchTerms, temperature=0).article_titles[:3]
        sources: dict[str, Source] = {}
        for term in terms:
            try:
                source = self._article(term)
            except (requests.RequestException, ValueError, KeyError) as exc:
                logger.warning("Wikipedia lookup failed for '%s': %s", term, type(exc).__name__)
                continue
            if source:
                sources.setdefault(source.title, source)
        found = list(sources.values())
        if not found:
            return []
        listing = "\n\n".join(f"{i}: {s.title}\n{s.text[:500]}" for i, s in enumerate(found))
        relevant = set(self.ai.generate(
            f"Which of these articles contain facts needed to explain the topic '{topic}'? Return their indexes."
            f"\n\n{listing}", RelevantSources, temperature=0).relevant_indexes)
        chosen = [s for i, s in enumerate(found) if i in relevant]
        logger.info("Sources: %s", ", ".join(s.title for s in chosen) or "none")
        return chosen

    def _article(self, term: str) -> Source | None:
        hits = self._get({"list": "search", "srsearch": term, "srlimit": 1})["query"]["search"]
        if not hits:
            return None
        page = self._get({"prop": "extracts", "explaintext": 1, "exsectionformat": "plain", "redirects": 1,
                          "titles": hits[0]["title"]})["query"]["pages"][0]
        text = re.split(r"\n(?:See also|References|Notes|Further reading|External links)\n", page.get("extract", ""))[0]
        return Source(page["title"], text[:MAX_CHARS]) if len(text) > 300 else None

    def _get(self, params: dict) -> dict:
        response = self.session.get(API, params={"action": "query", "format": "json", "formatversion": 2, **params},
                                    timeout=20)
        response.raise_for_status()
        return response.json()

    def popular_subjects(self, limit: int = 40) -> list[str]:
        """The most read articles of the last complete day."""
        for days in (1, 2):  # yesterday's figures can be late
            day = datetime.now(UTC) - timedelta(days=days)
            url = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/"
                   f"{day:%Y/%m/%d}")
            try:
                response = self.session.get(url, timeout=20)
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                titles = [a["article"].replace("_", " ") for a in response.json()["items"][0]["articles"]]
                return [t for t in titles if t != "Main Page" and ":" not in t][:limit]
            except (requests.RequestException, ValueError, KeyError, IndexError) as exc:
                logger.warning("Popular subjects are not available: %s", type(exc).__name__)
                return []
        return []
