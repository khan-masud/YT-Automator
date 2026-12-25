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


class AIClient:
    def __init__(self, api_key: str, models: tuple[str, ...], *, attempts: int = 3,
                 client: genai.Client | None = None):
        self.models = models
        self.attempts = attempts
        self.unavailable: dict[str, str] = {}  # model -> reason, reported in the run summary
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=_TIMEOUT_MS))

    def generate(self, prompt: str, schema: type[T], *, temperature: float = 1.0) -> T:
        """Returns a validated ``schema`` instance from the first model that produces one."""
        config = types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=schema, temperature=temperature,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        last_error: Exception | None = None

        for model in self.models:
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
                        self.unavailable[model] = "model not found or retired"
                    if exc.code not in _TRANSIENT_CODES:
                        logger.warning("Model %s failed (%s); trying the next model", model, exc.code)
                        break
                    reason = f"HTTP {exc.code}"
                except (httpx2.HTTPError, ValidationError) as exc:
                    # A malformed answer is random, so the same model is worth asking again.
                    last_error = exc
                    reason = type(exc).__name__
                logger.warning("Model %s attempt %d/%d failed: %s", model, attempt, self.attempts, reason)
                if attempt < self.attempts:
                    time.sleep(min(2**attempt + random.uniform(0, 2), 20))  # noqa: S311
        raise AIError(f"All Gemini models failed. Last error: {last_error}") from last_error

    def generate_image(self, prompt: str, model: str, aspect_ratio: str) -> bytes:
        """Returns one picture. Billed per successful request."""
        config = types.GenerateContentConfig(
            response_modalities=["IMAGE"], image_config=types.ImageConfig(aspect_ratio=aspect_ratio))
        last_error: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            try:
                response = self._client.models.generate_content(model=model, contents=prompt, config=config)
                for candidate in response.candidates or []:
                    for part in (candidate.content and candidate.content.parts) or []:
                        if part.inline_data and part.inline_data.data:
                            return part.inline_data.data
                raise AIError("The model returned no picture (the prompt may have been blocked)")
            except errors.APIError as exc:
                last_error = exc
                if exc.code not in _TRANSIENT_CODES:
                    break
            except httpx2.HTTPError as exc:
                last_error = exc
            if attempt < self.attempts:
                time.sleep(min(2**attempt + random.uniform(0, 2), 20))  # noqa: S311
        raise AIError(f"Image generation failed: {last_error}") from last_error

    def missing_models(self, extra: tuple[str, ...] = ()) -> list[str]:
        """Configured models that the API key cannot use."""
        available = {(m.name or "").removeprefix("models/") for m in self._client.models.list()}
        return [m for m in (*self.models, *extra) if m not in available]
