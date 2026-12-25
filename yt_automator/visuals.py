"""Finds free footage: Pexels, Pixabay, and freely licensed archive pictures from Wikimedia Commons."""

from __future__ import annotations

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

import requests
from pydantic import BaseModel

from yt_automator.ai_client import AIClient
from yt_automator.config import FormatSpec, Settings
from yt_automator.database import Database
from yt_automator.errors import AIError, QualityError
from yt_automator.models import Clip, Shot
from yt_automator.topics import keywords
from yt_automator.web import make_session

logger = logging.getLogger(__name__)
MIN_FOUND_RATIO = 0.6
_BANNED = re.compile(r"subscrib|youtube|notification|bell icon|like button|logo|watermark", re.IGNORECASE)


_FREE_LICENCE = re.compile(r"public domain|pd.*|cc0.*|cc by \d\.\d( \w\w)?", re.IGNORECASE)
_IMAGE_TYPES = ("image/jpeg", "image/png")


class ShotQuery(BaseModel):
    source: Literal["stock", "archive"]
    query: str


class Queries(BaseModel):
    shots: list[ShotQuery]


def fallback_query(text: str) -> str:
    """Keywords from the narration that is spoken during the shot."""
    ranked = sorted(keywords(text), key=lambda w: (-len(w), w))
    return " ".join(ranked[:2]) or "nature landscape"


def build_queries(ai: AIClient, shots: list[Shot]) -> list[ShotQuery]:
    """Exactly one usable query per shot, whatever the model returns."""
    numbered = "\n".join(f"{i + 1}. {s.text}" for i, s in enumerate(shots))
    try:
        queries = ai.generate(
            f"The narration below has {len(shots)} numbered shots. For each shot, in order, give one "
            "English search query of 2 to 4 words for something concrete that can be seen.\n"
            "- source 'stock': generic filmed scenes, such as 'honey dripping spoon'. Prefer this.\n"
            "- source 'archive': real pictures from Wikimedia Commons. Use it only when the shot names one specific "
            "historical person, place, artwork, species, machine or space object, and query exactly that name.\n"
            "Show what the shot says, not its mood. Do not repeat a query.\n"
            "Never ask for buttons, logos, text, interfaces or subscribe "
            f"animations.\n\n{numbered}", Queries, temperature=0.7).shots
    except AIError as exc:
        logger.warning("Using keyword queries because the AI failed: %s", exc)
        queries = []
    result = []
    for i, shot in enumerate(shots):
        planned = queries[i] if i < len(queries) else None
        if planned and planned.query.strip() and not _BANNED.search(planned.query):
            result.append(ShotQuery(source=planned.source, query=" ".join(planned.query.split())))
        else:
            result.append(ShotQuery(source="stock", query=fallback_query(shot.text)))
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
        self.pixabay_key = settings.pixabay_api_key
        self.session = session or make_session(settings.wikimedia_contact)

    def fetch(self, shots: list[Shot], spec: FormatSpec, folder: Path) -> tuple[list[Clip], list[str]]:
        """Returns one clip per shot and the asset ids to remember."""
        folder.mkdir(parents=True, exist_ok=True)
        count = len(shots)
        queries = build_queries(self.ai, shots)
        logger.info("Footage queries: %s", [f"{q.source}: {q.query}" for q in queries])
        used = self.db.recent_assets()
        picks = []
        for query in queries:  # sequential, so that two scenes cannot pick the same asset
            pick = self._find(query, spec, used)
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

    def _find(self, query: ShotQuery, spec: FormatSpec, used: set[str]) -> dict[str, Any] | None:
        """The first source with an unused result."""
        text = query.query
        return ((query.source == "archive" and self._search_commons(text, used))
                or self._search("video", text, spec, used)
                or (self.pixabay_key and self._search_pixabay(text, spec, used))
                or self._search("photo", text, spec, used) or None)

    def _search_pixabay(self, query: str, spec: FormatSpec, used: set[str]) -> dict[str, Any] | None:
        try:
            response = self.session.get("https://pixabay.com/api/videos/", timeout=20, params={
                "key": self.pixabay_key, "q": query, "per_page": 20, "safesearch": "true"})
            response.raise_for_status()
            hits = response.json().get("hits", [])
        except (requests.RequestException, ValueError) as exc:
            # The key is part of the URL, so only the type of the error is logged.
            logger.warning("Pixabay search failed for '%s': %s", query, type(exc).__name__)
            return None
        for hit in hits:
            asset = f"pixabay:video:{hit['id']}"
            files = [{**f, "link": f.get("url")} for f in hit["videos"].values()]
            file = choose_video_file(files, spec.size)
            # Pixabay cannot filter videos by orientation; a landscape clip would lose most of its width in a Short.
            if asset not in used and file and (file["height"] > file["width"]) == (spec.orientation == "portrait"):
                return {"asset": asset, "url": file["link"], "kind": "video", "credit": f"{hit['user']} (Pixabay)"}
        return None

    def _search_commons(self, query: str, used: set[str]) -> dict[str, Any] | None:
        """A public-domain, CC0 or CC BY picture. Share-alike and other licences are skipped."""
        try:
            response = self.session.get("https://commons.wikimedia.org/w/api.php", timeout=20, params={
                "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrnamespace": 6,
                "gsrsearch": f"filetype:bitmap {query}", "gsrlimit": 20, "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920,
                "iiextmetadatafilter": "LicenseShortName|Artist"})
            response.raise_for_status()
            pages = response.json().get("query", {}).get("pages", [])
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Wikimedia search failed for '%s': %s", query, type(exc).__name__)
            return None
        for page in sorted(pages, key=lambda p: p.get("index", 0)):
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            licence = meta.get("LicenseShortName", {}).get("value", "")
            asset = f"commons:{page['pageid']}"
            if (asset in used or not _FREE_LICENCE.fullmatch(licence) or info.get("mime") not in _IMAGE_TYPES
                    or min(info.get("width", 0), info.get("height", 0)) < 700):
                continue
            artist = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", meta.get("Artist", {}).get("value", ""))).split())
            return {"asset": asset, "url": info.get("thumburl") or info["url"], "kind": "image", "fit": True,
                    "credit": f"{artist[:60] or 'Unknown author'} ({licence}, {info['descriptionurl']})"}
        return None

    def _search(self, kind: str, query: str, spec: FormatSpec, used: set[str]) -> dict[str, Any] | None:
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
                return {"asset": asset, "url": link, "kind": "image", "credit": f"{credit} (Pexels)"}
            file = choose_video_file(item["video_files"], spec.size)
            if file:
                options.append((item.get("duration", 0) < spec.shot_seconds * 1.4, {
                    "asset": asset, "url": file["link"], "kind": "video",
                    "credit": f"{item['user']['name']} (Pexels)"}))
        # Results come by relevance; min() is stable, so only too-short clips move back.
        return min(options, key=lambda o: o[0])[1] if options else None

    def _download(self, pick: dict[str, Any] | None, stem: Path) -> Clip | None:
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
        return Clip(str(path), pick["kind"], pick["credit"], fit=pick.get("fit", False))
