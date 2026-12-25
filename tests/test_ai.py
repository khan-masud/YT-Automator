import json
from types import SimpleNamespace

import httpx2
import pytest
from conftest import FakeAI
from google.genai import errors
from pydantic import BaseModel

from yt_automator import ai_client
from yt_automator.ai_client import AIClient
from yt_automator.errors import AIError, QualityError
from yt_automator.script_generator import ScriptGenerator


class Out(BaseModel):
    value: int


def client(monkeypatch, *answers):
    monkeypatch.setattr(ai_client.time, "sleep", lambda _: None)
    answers, calls = list(answers), []

    def generate_content(model, contents, config):
        calls.append(model)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer)

    fake = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    return AIClient("k", ("a", "b"), client=fake), calls


def api_error(code):
    return errors.APIError(code, {"error": {"code": code, "message": "m", "status": "S"}})


def test_malformed_json_is_retried_on_the_same_model(monkeypatch):
    ai, calls = client(monkeypatch, '{"value": 1', '{"value": 2}')
    assert ai.generate("p", Out).value == 2 and calls == ["a", "a"]


def test_retired_model_is_reported_and_not_asked_again(monkeypatch):
    ai, calls = client(monkeypatch, api_error(404), '{"value": 1}', '{"value": 2}')
    ai.generate("p", Out)
    ai.generate("p", Out)
    assert calls == ["a", "b", "b"] and "a" in ai.unavailable


def test_transient_errors_cascade(monkeypatch):
    ai, calls = client(monkeypatch, api_error(503), httpx2.ConnectError("x"), api_error(429), '{"value": 1}')
    ai.generate("p", Out)
    assert calls == ["a", "a", "a", "b"]


def test_rejected_key_stops_at_once(monkeypatch):
    ai, calls = client(monkeypatch, api_error(403))
    with pytest.raises(AIError):
        ai.generate("p", Out)
    assert calls == ["a"]


def test_real_sdk_request(monkeypatch):
    """Sends a request through the real SDK, to catch incompatible SDK updates."""
    from google import genai
    from google.genai import types
    seen = {}

    def handler(request):
        seen["path"], seen["body"] = request.url.path, json.loads(request.content)
        if "image" in request.url.path:
            part = {"inlineData": {"mimeType": "image/png", "data": "aGk="}}
        else:
            part = {"text": '{"value": 5}'}
        return httpx2.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [part]}}]})

    sdk = genai.Client(api_key="k", http_options=types.HttpOptions(
        httpx_client=httpx2.Client(transport=httpx2.MockTransport(handler))))
    ai = AIClient("k", ("m",), client=sdk)
    assert ai.generate("p", Out).value == 5
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert ai.generate_image("p", "m-image", "9:16") == b"hi"
    assert "9:16" in json.dumps(seen["body"])


def script(words, title="A perfectly fine title"):
    return {"title": title, "description": "d", "tags": ["t"], "thumbnail_text": "x",
            "sections": [{"heading": "h", "text": "word " * words}]}


def test_script_is_rewritten_after_failed_checks(settings):
    ai = FakeAI(ScriptOut=[script(10), script(100), script(100)],
                FactReport=[{"issues": [{"claim": "c", "problem": "false"}]}, {"issues": []}])
    ScriptGenerator(settings, ai).write("t", "short")
    prompts = [p for name, p in ai.prompts if name == "ScriptOut"]
    assert "has 10 words" in prompts[1] and "Factual problem: 'c'" in prompts[2]


def test_script_gives_up_instead_of_publishing_a_bad_one(settings):
    ai = FakeAI(ScriptOut=script(100, "Taken title"))
    with pytest.raises(QualityError):
        ScriptGenerator(settings, ai).write("t", "short", ["taken title"])
