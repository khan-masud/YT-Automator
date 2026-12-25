"""Gemini client with schema-validated JSON, retries and a model cascade."""

from __future__ import annotations

import logging
import random
import time
from typing import TypeVar

import httpx2
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from yt_automator.errors import AIError

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_TRANSIENT_CODES = {408, 429, 500, 502, 503, 504}
_AUTH_CODES = {401, 403}
_TIMEOUT_MS = 120_000
_COOLDOWN_SECONDS = 600


class AIClient:
    def __init__(self, api_key: str, models: tuple[str, ...], writer_models: tuple[str, ...] = (), *,
                 attempts: int = 3, client: genai.Client | None = None):
        self.models = models
        self.writer_models = writer_models
        self.attempts = attempts
        self.unavailable: dict[str, str] = {}  # model -> reason, reported in the run summary
        self._busy_until: dict[str, float] = {}  # overloaded models are asked last until then
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=_TIMEOUT_MS))

    def generate(self, prompt: str, schema: type[T], *, temperature: float = 1.0, writer: bool = False) -> T:
        """Returns a validated ``schema`` instance from the first model that produces one.

        ``writer`` asks the stronger models first.
        """
        config = types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=schema, temperature=temperature,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        last_error: Exception | None = None

        wanted = dict.fromkeys((self.writer_models if writer else ()) + self.models)
        now = time.monotonic()
        for model in sorted(wanted, key=lambda m: self._busy_until.get(m, 0) > now):  # keeps the order otherwise
            if model in self.unavailable:
                continue
            for attempt in range(1, self.attempts + 1):
                try:
                    response = self._client.models.generate_content(model=model, contents=prompt, config=config)
                    return schema.model_validate_json(response.text or "")
                except errors.APIError as exc:
                    last_error = exc
                    if exc.code in _AUTH_CODES or "API key not valid" in str(exc):
                        raise AIError(f"Gemini rejected the API key or project: {exc}") from exc
                    if exc.code == 404:
                        # A retired model stays retired: do not ask it again in this run.
                        self.unavailable[model] = "model not found or retired; update the model list"
                    if exc.code == 429 and "PerDay" in str(exc):
                        self.unavailable[model] = "the free daily limit is used up"
                        logger.warning("Model %s: free daily limit reached", model)
                        break
                    if exc.code not in _TRANSIENT_CODES:
                        logger.warning("Model %s failed (%s); trying the next model", model, exc.code)
                        break
                    reason = f"HTTP {exc.code}"
                except (httpx2.HTTPError, ValidationError) as exc:
                    # A malformed answer is random, so the same model is worth asking again.
                    last_error = exc
                    reason = type(exc).__name__
                logger.warning("Model %s attempt %d/%d failed: %s", model, attempt, self.attempts, reason)
                hung = reason == "HTTP 504" or isinstance(last_error, httpx2.TimeoutException)
                if attempt == self.attempts or hung:
                    self._busy_until[model] = time.monotonic() + _COOLDOWN_SECONDS
                    break  # a model that hangs once usually hangs again
                # Free limits are counted per minute, so a 429 needs a longer pause.
                pause = 20 * attempt if reason == "HTTP 429" else 2**attempt
                time.sleep(pause + random.uniform(0, 2))  # noqa: S311
        raise AIError(f"All Gemini models failed. Last error: {last_error}") from last_error

    def missing_models(self) -> list[str]:
        """Configured models that the API key cannot use."""
        available = {(m.name or "").removeprefix("models/") for m in self._client.models.list()}
        return [m for m in dict.fromkeys(self.models + self.writer_models) if m not in available]
