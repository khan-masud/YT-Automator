"""Free AI pictures from Cloudflare Workers AI.

Accounts on the Workers Free plan get 10,000 neurons a day and cannot be billed: beyond the
allowance, requests fail. This client also counts neurons itself and stops below that limit,
so an account on a paid plan is not charged by this tool either.
"""

from __future__ import annotations

import base64
import binascii
import logging
import math
import threading
import time

import requests

from yt_automator.config import Settings
from yt_automator.database import Database
from yt_automator.errors import AIError

logger = logging.getLogger(__name__)

MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
SIZES = {"9:16": (768, 1344), "16:9": (1344, 768)}
DAILY_NEURONS = 9_500
_NEURONS_PER_TILE = 26.05
_ATTEMPTS = 3


def neurons(size: tuple[int, int]) -> int:
    """Highest possible cost of a picture, billed per started 512x512 tile."""
    return math.ceil(math.ceil(size[0] / 512) * math.ceil(size[1] / 512) * _NEURONS_PER_TILE)


class ImageClient:
    def __init__(self, settings: Settings, db: Database, session: requests.Session | None = None):
        self.db = db
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/run/{MODEL}"
        self.headers = {"Authorization": f"Bearer {settings.cloudflare_api_token}"}
        self.session = session or requests.Session()
        self._lock = threading.Lock()

    def generate(self, prompt: str, aspect_ratio: str) -> bytes:
        size = SIZES[aspect_ratio]
        for attempt in range(1, _ATTEMPTS + 1):
            with self._lock:
                # Reserved before the request, because a request that times out may still count.
                if not self.db.reserve_neurons(neurons(size), DAILY_NEURONS):
                    raise AIError("The free daily picture allowance is used up")
            try:
                # The model takes multipart form fields, also when there is no file.
                response = self.session.post(self.url, headers=self.headers, timeout=120, files={
                    "prompt": (None, prompt[:2000]), "width": (None, str(size[0])), "height": (None, str(size[1]))})
            except requests.RequestException as exc:
                reason = type(exc).__name__
            else:
                if response.ok:
                    return self._decode(response)
                reason = f"HTTP {response.status_code}: {response.text[:200]}"
                if response.status_code not in (408, 429, 500, 502, 503, 504) or "allocation" in response.text:
                    raise AIError(f"Cloudflare refused the picture ({reason})")
            if attempt < _ATTEMPTS:
                time.sleep(4 * attempt)
        raise AIError(f"Cloudflare did not answer ({reason})")

    @staticmethod
    def _decode(response: requests.Response) -> bytes:
        if response.headers.get("Content-Type", "").startswith("image/"):
            return response.content
        try:
            data = base64.b64decode(response.json()["result"]["image"], validate=True)
        except (ValueError, KeyError, TypeError, binascii.Error) as exc:
            raise AIError("Cloudflare returned no picture") from exc
        if len(data) < 1024:
            raise AIError("Cloudflare returned an empty picture")
        return data
