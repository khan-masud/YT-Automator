"""Settings, loaded from the environment, ``.env`` and an optional channel profile.

Precedence: environment variable > ``channels/<name>.toml`` > built-in default.
An empty environment variable counts as unset, because GitHub Actions passes
undefined ``vars.*`` as empty strings.
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import dotenv_values

from yt_automator.errors import ConfigError

BASE_DIR = Path(__file__).resolve().parent.parent
PRIVACY_STATUSES = ("public", "private", "unlisted")
VISUAL_MODES = ("auto", "ai", "footage")

DEFAULT_CATEGORIES = (
    "human body and health", "animal behaviour", "oceans and marine life", "space and astronomy",
    "ancient history", "modern history", "inventions and engineering", "geography and extreme places",
    "food and cooking", "language and writing", "mathematics and probability", "psychology",
    "plants and fungi", "weather and climate", "art and music", "economics and money",
    "transport and infrastructure", "computing and the internet", "sports and games",
    "everyday objects and materials",
)


@dataclass(frozen=True)
class FormatSpec:
    """Rendering and content limits of one video format."""

    name: str
    size: tuple[int, int]
    orientation: str
    shot_seconds: float
    aspect_ratio: str
    min_words: int
    max_words: int
    min_seconds: float
    max_seconds: float


FORMATS: dict[str, FormatSpec] = {
    "short": FormatSpec("short", (1080, 1920), "portrait", 2.4, "9:16", 65, 130, 15, 75),
    "long": FormatSpec("long", (1920, 1080), "landscape", 4.5, "16:9", 600, 1300, 180, 900),
}


@dataclass(frozen=True)
class Settings:
    channel: str = "default"
    gemini_api_key: str = field(default="", repr=False)
    pexels_api_key: str = field(default="", repr=False)
    pixabay_api_key: str = field(default="", repr=False)
    cloudflare_account_id: str = field(default="", repr=False)
    cloudflare_api_token: str = field(default="", repr=False)
    # Only models with a free tier. The stronger ones have small daily limits, so they only write scripts.
    gemini_models: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash")
    gemini_writer_models: tuple[str, ...] = ("gemini-3.8-flash", "gemini-3.6-flash")
    wikimedia_contact: str = ""
    niche: str = "interesting facts and educational content for a general audience"
    categories: tuple[str, ...] = DEFAULT_CATEGORIES
    language: str = "English"
    fact_check: bool = True
    shorts_count: int = 1
    longs_count: int = 1

    # "auto" draws pictures when the free Cloudflare account is set up, and uses footage otherwise.
    visual_mode: str = "auto"
    ai_images_short: int = 14  # together with the long video this stays inside the free daily allowance
    ai_images_long: int = 36
    visual_styles: tuple[str, ...] = ()

    tts_voices: tuple[str, ...] = ("en-US-AndrewMultilingualNeural",)
    tts_rate: str = "+6%"
    tts_fallback: bool = True
    tts_fallback_lang: str = "en"

    caption_font: str = "Montserrat ExtraBold"
    caption_words: int = 3
    transition_seconds: float = 0.2
    sound_effects: bool = True
    render_workers: int = 2
    music_dir: Path = BASE_DIR / "music"
    music_volume_db: float = -22.0

    privacy_status: str = "public"
    approval_mode: bool = False
    publish_time: str = ""
    publish_timezone: str = "UTC"
    youtube_category_id: str = "27"
    synthetic_media: bool = False
    custom_thumbnails: bool = True
    playlist_short: str = ""
    playlist_long: str = ""

    telegram_bot_token: str = field(default="", repr=False)
    telegram_chat_id: str = field(default="", repr=False)
    discord_webhook_url: str = field(default="", repr=False)

    client_secrets_file: Path = BASE_DIR / "client_secrets.json"
    token_file: Path = BASE_DIR / "youtube_token.json"
    output_dir: Path = BASE_DIR / "output"
    logs_dir: Path = BASE_DIR / "logs"
    data_dir: Path = BASE_DIR / "data"
    queue_file: Path = BASE_DIR / "topics_queue.txt"

    @property
    def draws_pictures(self) -> bool:
        return self.visual_mode != "footage" and bool(self.cloudflare_account_id and self.cloudflare_api_token)

    @property
    def db_file(self) -> Path:
        name = "yt_automator" if self.channel == "default" else self.channel
        return self.data_dir / f"{name}.db"

    def image_budget(self, video_format: str) -> int:
        return self.ai_images_short if video_format == "short" else self.ai_images_long

    def playlist_for(self, video_format: str) -> str:
        return self.playlist_short if video_format == "short" else self.playlist_long

    def require(self, *names: str) -> None:
        missing = [n.upper() for n in names if not getattr(self, n)]
        if missing:
            raise ConfigError(f"Missing required settings: {', '.join(missing)}")

    def validate(self) -> None:
        if self.privacy_status not in PRIVACY_STATUSES:
            raise ConfigError(f"YOUTUBE_PRIVACY_STATUS must be one of {', '.join(PRIVACY_STATUSES)}")
        if self.visual_mode not in VISUAL_MODES:
            raise ConfigError(f"VISUAL_MODE must be one of {', '.join(VISUAL_MODES)}")
        if self.visual_mode == "ai" and not self.draws_pictures:
            raise ConfigError("VISUAL_MODE=ai needs CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN")
        if self.cloudflare_account_id and not re.fullmatch(r"[0-9a-fA-F]{32}", self.cloudflare_account_id):
            raise ConfigError("CLOUDFLARE_ACCOUNT_ID must have 32 hexadecimal characters")
        if not 3 <= self.ai_images_short <= 60 or not 3 <= self.ai_images_long <= 60:
            raise ConfigError("AI_IMAGES_SHORT and AI_IMAGES_LONG must be between 3 and 60")
        if not re.fullmatch(r"[+-]\d{1,2}%", self.tts_rate):
            raise ConfigError("TTS_RATE must look like +6% or -10%")
        for name in ("shorts_count", "longs_count"):
            if not 0 <= getattr(self, name) <= 20:
                raise ConfigError(f"{name} must be between 0 and 20")
        if not self.gemini_models or not self.tts_voices or not self.categories:
            raise ConfigError("GEMINI_MODELS, TTS_VOICES and TOPIC_CATEGORIES must not be empty")
        if not 1 <= self.caption_words <= 8:
            raise ConfigError("CAPTION_WORDS must be between 1 and 8")
        if not 0 <= self.transition_seconds <= 1:
            raise ConfigError("TRANSITION_SECONDS must be between 0 and 1")
        if self.render_workers < 1:
            raise ConfigError("RENDER_WORKERS must be at least 1")
        if self.publish_time:
            try:
                time.fromisoformat(self.publish_time)
                datetime.now(ZoneInfo(self.publish_timezone))
            except (ValueError, KeyError, OSError) as exc:
                raise ConfigError(f"Invalid PUBLISH_TIME or PUBLISH_TIMEZONE: {exc}") from exc


def _bool(value: object) -> bool:
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"'{value}' is not a boolean")


def _list(value: object) -> tuple[str, ...]:
    items = value if isinstance(value, list) else str(value).split(",")
    return tuple(str(i).strip() for i in items if str(i).strip())


def _path(value: object) -> Path:
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else BASE_DIR / path


# Environment variable -> (settings field, parser). Channel profiles use the lower-case field name.
_ENV = {
    "GEMINI_API_KEY": ("gemini_api_key", str),
    "PEXELS_API_KEY": ("pexels_api_key", str),
    "PIXABAY_API_KEY": ("pixabay_api_key", str),
    "CLOUDFLARE_ACCOUNT_ID": ("cloudflare_account_id", str),
    "CLOUDFLARE_API_TOKEN": ("cloudflare_api_token", str),
    "GEMINI_MODELS": ("gemini_models", _list),
    "GEMINI_WRITER_MODELS": ("gemini_writer_models", _list),
    "WIKIMEDIA_CONTACT": ("wikimedia_contact", str),
    "CHANNEL_NICHE": ("niche", str),
    "TOPIC_CATEGORIES": ("categories", _list),
    "CONTENT_LANGUAGE": ("language", str),
    "FACT_CHECK": ("fact_check", _bool),
    "DAILY_SHORTS_COUNT": ("shorts_count", int),
    "DAILY_LONGFORM_COUNT": ("longs_count", int),
    "VISUAL_MODE": ("visual_mode", str),
    "AI_IMAGES_SHORT": ("ai_images_short", int),
    "AI_IMAGES_LONG": ("ai_images_long", int),
    "VISUAL_STYLES": ("visual_styles", lambda v: _list(v if isinstance(v, list) else str(v).replace(";", "\n"
                                                      ).splitlines())),
    "TTS_VOICES": ("tts_voices", _list),
    "TTS_RATE": ("tts_rate", str),
    "TTS_FALLBACK": ("tts_fallback", _bool),
    "TTS_FALLBACK_LANG": ("tts_fallback_lang", str),
    "CAPTION_FONT": ("caption_font", str),
    "CAPTION_WORDS": ("caption_words", int),
    "TRANSITION_SECONDS": ("transition_seconds", float),
    "SOUND_EFFECTS": ("sound_effects", _bool),
    "RENDER_WORKERS": ("render_workers", int),
    "MUSIC_DIR": ("music_dir", _path),
    "MUSIC_VOLUME_DB": ("music_volume_db", float),
    "YOUTUBE_PRIVACY_STATUS": ("privacy_status", str),
    "APPROVAL_MODE": ("approval_mode", _bool),
    "PUBLISH_TIME": ("publish_time", str),
    "PUBLISH_TIMEZONE": ("publish_timezone", str),
    "YOUTUBE_CATEGORY_ID": ("youtube_category_id", str),
    "DECLARE_SYNTHETIC_MEDIA": ("synthetic_media", _bool),
    "CUSTOM_THUMBNAILS": ("custom_thumbnails", _bool),
    "PLAYLIST_SHORT_ID": ("playlist_short", str),
    "PLAYLIST_LONG_ID": ("playlist_long", str),
    "TELEGRAM_BOT_TOKEN": ("telegram_bot_token", str),
    "TELEGRAM_CHAT_ID": ("telegram_chat_id", str),
    "DISCORD_WEBHOOK_URL": ("discord_webhook_url", str),
    "YOUTUBE_CLIENT_SECRETS_FILE": ("client_secrets_file", _path),
    "YOUTUBE_TOKEN_FILE": ("token_file", _path),
    "OUTPUT_DIR": ("output_dir", _path),
    "LOGS_DIR": ("logs_dir", _path),
    "DATA_DIR": ("data_dir", _path),
    "TOPIC_QUEUE_FILE": ("queue_file", _path),
}
_PARSERS = dict(_ENV.values())
_SECRET_FIELDS = {"gemini_api_key", "pexels_api_key", "pixabay_api_key", "cloudflare_account_id",
                  "cloudflare_api_token", "telegram_bot_token", "discord_webhook_url"}


def load_settings(channel: str | None = None, env: Mapping[str, str] | None = None) -> Settings:
    """Builds validated settings. ``env`` replaces the real environment in tests."""
    if env is None:
        env = {**{k: v or "" for k, v in dotenv_values(BASE_DIR / ".env").items()}, **os.environ}

    channel = (channel or env.get("CHANNEL") or "default").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", channel):
        raise ConfigError("Channel names may only contain lower-case letters, digits, '-' and '_'")

    raw: dict[str, tuple[str, object]] = {}
    profile = BASE_DIR / "channels" / f"{channel}.toml"
    if profile.exists():
        with profile.open("rb") as fh:
            for key, value in tomllib.load(fh).items():
                if key not in _PARSERS:
                    raise ConfigError(f"Unknown setting '{key}' in {profile.name}")
                if key in _SECRET_FIELDS:
                    raise ConfigError(f"'{key}' is a secret: set it in the environment, not in {profile.name}")
                raw[key] = (f"{profile.name}:{key}", value)
    elif channel != "default":
        raise ConfigError(f"Channel profile not found: channels/{channel}.toml")

    for variable, (name, _) in _ENV.items():
        value = (env.get(variable) or "").strip()
        if value:
            raw[name] = (variable, value)

    values = {}
    for name, (source, value) in raw.items():
        try:
            values[name] = _PARSERS[name](value)
        except ValueError as exc:
            raise ConfigError(f"Invalid value for {source}: {exc}") from exc

    settings = Settings(channel=channel, **values)
    settings.validate()
    for directory in (settings.output_dir, settings.logs_dir, settings.data_dir):
        directory.mkdir(parents=True, exist_ok=True)
    return settings
