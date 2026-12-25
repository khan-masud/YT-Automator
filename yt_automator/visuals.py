"""Finds and downloads stock footage from Pexels."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests
from pydantic import BaseModel
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from yt_automator.ai_client import AIClient
from yt_automator.config import FormatSpec, Settings
from yt_automator.database import Database
from yt_automator.errors import AIError, QualityError
from yt_automator.models import Clip, Shot
from yt_automator.topics import keywords

logger = logging.getLogger(__name__)
MIN_FOUND_RATIO = 0.6
_BANNED = re.compile(r"subscrib|youtube|notification|bell icon|like button|logo|watermark", re.IGNORECASE)


class Queries(BaseModel):
    queries: list[str]


def fallback_query(text: str) -> str:
    """Keywords from the narration that is spoken during the shot."""
    ranked = sorted(keywords(text), key=lambda w: (-len(w), w))
    return " ".join(ranked[:2]) or "nature landscape"


def build_queries(ai: AIClient, shots: list[Shot]) -> list[str]:
    """Exactly one usable query per shot, whatever the model returns."""
    numbered = "\n".join(f"{i + 1}. {s.text}" for i, s in enumerate(shots))
    try:
        queries = ai.generate(
            f"The narration below has {len(shots)} numbered shots. For each shot, in order, give one "
            "English stock-footage search query of 2 to 4 words describing something concrete that a camera can "
            "film. Do not repeat a query. Never ask for buttons, logos, text, interfaces or subscribe "
            f"animations.\n\n{numbered}", Queries, temperature=0.7).queries
    except AIError as exc:
        logger.warning("Using keyword queries because the AI failed: %s", exc)
        queries = []
    result = []
    for i, shot in enumerate(shots):
        query = " ".join(queries[i].split()) if i < len(queries) else ""
        result.append(query if query and not _BANNED.search(query) else fallback_query(shot.text))
    return result


def choose_video_file(files: list[dict[str, Any]], size: tuple[int, int]) -> dict[str, Any] | None:
    """The smallest file that covers the frame, or else the largest one. Avoids 4K downloads."""
    usable = [f for f in files if f.get("width") and f.get("height") and f.get("link")]
    if not usable:
        return None
    covering = [f for f in usable if f["width"] >= size[0] and f["height"] >= size[1]]
    if covering:
        return min(covering, key=lambda f: f["width"] * f["height"])
    return max(usable, key=lambda f: f["width"] * f["height"])


class VisualFetcher:
    def __init__(self, settings: Settings, db: Database, ai: AIClient, session: requests.Session | None = None):
        self.db, self.ai = db, ai
        self.api_headers = {"Authorization": settings.pexels_api_key}
        if session is None:
            session = requests.Session()
            retry = Retry(total=4, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                          allowed_methods=("GET",), respect_retry_after_header=True)
            session.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=8))
        self.session = session

    def fetch(self, shots: list[Shot], spec: FormatSpec, folder: Path) -> tuple[list[Clip], list[str]]:
        """Returns one clip per shot and the asset ids to remember."""
        folder.mkdir(parents=True, exist_ok=True)
        count = len(shots)
        queries = build_queries(self.ai, shots)
        logger.info("Footage queries: %s", queries)
        used = self.db.recent_assets()
        picks = []
        for query in queries:  # sequential, so that two scenes cannot pick the same asset
            pick = self._search("video", query, spec, used) or self._search("photo", query, spec, used)
            if pick:
                used.add(pick["asset"])
            picks.append(pick)

        with ThreadPoolExecutor(max_workers=4) as pool:
            clips = list(pool.map(lambda p: self._download(p[1], folder / f"clip_{p[0]:02d}"), enumerate(picks)))
        found = [c for c in clips if c]
        logger.info("Found footage for %d of %d scenes", len(found), count)
        if len(found) < max(1, count * MIN_FOUND_RATIO):
            raise QualityError(f"Footage found for only {len(found)} of {count} scenes")
        # A missing scene shows other footage of the same video instead of an empty screen.
        filled = [c or found[(i + len(found) // 2) % len(found)] for i, c in enumerate(clips)]
        assets = [p["asset"] for p, c in zip(picks, clips, strict=True) if p and c]
        return filled, assets

    def _search(self, kind: str, query: str, spec: FormatSpec, used: set[str]) -> dict[str, str] | None:
        url = f"https://api.pexels.com/{'videos' if kind == 'video' else 'v1'}/search"
        params = {"query": query, "orientation": spec.orientation, "per_page": 20}
        try:
            response = self.session.get(url, headers=self.api_headers, params=params, timeout=20)
            if response.status_code in (401, 403):
                raise QualityError("Pexels rejected PEXELS_API_KEY")
            response.raise_for_status()
            items = response.json().get(f"{kind}s", [])
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Pexels %s search failed for '%s': %s", kind, query, type(exc).__name__)
            return None
        options = []
        for item in items:
            asset = f"pexels:{kind}:{item['id']}"
            if asset in used:
                continue
            if kind == "photo":
                link, credit = item["src"]["original"] + "?auto=compress&cs=tinysrgb&w=2160", item["photographer"]
                return {"asset": asset, "url": link, "kind": "image", "credit": credit}
            file = choose_video_file(item["video_files"], spec.size)
            if file:
                options.append((item.get("duration", 0) < spec.shot_seconds * 1.4, {
                    "asset": asset, "url": file["link"], "kind": "video", "credit": item["user"]["name"]}))
        # Results come by relevance; min() is stable, so only too-short clips move back.
        return min(options, key=lambda o: o[0])[1] if options else None

    def _download(self, pick: dict[str, str] | None, stem: Path) -> Clip | None:
        if not pick:
            return None
        path = stem.with_suffix(".mp4" if pick["kind"] == "video" else ".jpg")
        try:
            # The API key is not sent here: files are served from a different host.
            with self.session.get(pick["url"], stream=True, timeout=(10, 60)) as response:
                response.raise_for_status()
                with path.open("wb") as fh:
                    for chunk in response.iter_content(1 << 18):
                        fh.write(chunk)
            if path.stat().st_size < 1024:
                raise ValueError("file is empty")
        except (requests.RequestException, OSError, ValueError) as exc:
            logger.warning("Download failed for %s: %s", pick["asset"], type(exc).__name__)
            path.unlink(missing_ok=True)
            return None
        return Clip(str(path), pick["kind"], pick["credit"])
