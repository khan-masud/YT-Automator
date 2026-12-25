"""HTTP session with retries, shared by the free data sources."""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from yt_automator import __version__

# Wikimedia asks for a descriptive client name. Contact details are only sent if the user sets them.
USER_AGENT = f"yt-automator/{__version__} (educational video tool; python-requests)"


def make_session(contact: str = "") -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = f"{USER_AGENT} {contact}".strip()
    retry = Retry(total=4, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504), allowed_methods=("GET",),
                  respect_retry_after_header=True)
    session.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=8))
    return session
