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
from yt_automator.research import Source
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


def test_overloaded_model_is_asked_last_afterwards(monkeypatch):
    ok = '{"value": 1}'
    ai, calls = client(monkeypatch, *[api_error(503)] * 3, ok, ok, httpx2.ReadTimeout("x"), ok)
    ai.generate("p", Out)
    ai.generate("p", Out)
    assert calls == ["a", "a", "a", "b", "b"]
    ai.generate("p", Out)  # b hangs once, so a gets another chance
    assert calls[5:] == ["b", "a"]


def test_server_side_timeout_is_not_repeated(monkeypatch):
    ai, calls = client(monkeypatch, api_error(504), '{"value": 1}')
    ai.generate("p", Out)
    assert calls == ["a", "b"]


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
        part = {"text": '{"value": 5}'}
        return httpx2.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [part]}}]})

    sdk = genai.Client(api_key="k", http_options=types.HttpOptions(
        httpx_client=httpx2.Client(transport=httpx2.MockTransport(handler))))
    ai = AIClient("k", ("m",), client=sdk)
    assert ai.generate("p", Out).value == 5
    assert seen["body"]["generationConfig"]["responseMimeType"] == "application/json"


def script(words, title="A perfectly fine title"):
    return {"title": title, "description": "d", "tags": ["t"], "thumbnail_text": "x",
            "sections": [{"heading": "h", "text": "word " * words}]}


HOOKS = {"hooks": [{"text": "Weak", "curiosity": 5, "clarity": 5, "honesty": 9},
                   {"text": "Lie", "curiosity": 10, "clarity": 10, "honesty": 2},
                   {"text": "Strong", "curiosity": 9, "clarity": 9, "honesty": 8}]}


def review(score=9, issues=(), improvements=()):
    return {"issues": [{"claim": c, "problem": "false"} for c in issues], "hook_score": score, "pacing_score": 9,
            "clarity_score": 9, "improvements": list(improvements)}


def test_script_is_rewritten_after_failed_checks(settings):
    ai = FakeAI(Hooks=HOOKS, ScriptOut=[script(10), script(100), script(100)], Review=[review(issues=["c"]), review()])
    result = ScriptGenerator(settings, ai).write("t", "short", sources=[Source("Honey", "Honey facts")])
    prompts = [p for name, p in ai.prompts if name == "ScriptOut"]
    assert "version of it: Strong" in prompts[0] and "Honey facts" in prompts[0]
    assert "has 10 words" in prompts[1] and "Factual problem: 'c'" in prompts[2]
    assert all("TITLE: " in p for name, p in ai.prompts if name == "Review")
    assert result.source_urls == ["https://en.wikipedia.org/wiki/Honey"]


def test_style_advice_causes_one_rewrite_but_errors_always_block(settings):
    ai = FakeAI(Hooks=HOOKS, ScriptOut=script(100), Review=review(5, improvements=["cut it"]))
    ScriptGenerator(settings, ai).write("t", "short")
    assert [n for n, _ in ai.prompts].count("ScriptOut") == 2
    ai = FakeAI(Hooks=HOOKS, ScriptOut=script(100), Review=review(issues=["c"]))
    with pytest.raises(QualityError):
        ScriptGenerator(settings, ai).write("t", "short")


def test_script_gives_up_instead_of_publishing_a_bad_one(settings):
    ai = FakeAI(Hooks=HOOKS, ScriptOut=script(100, "Taken title"))
    with pytest.raises(QualityError):
        ScriptGenerator(settings, ai).write("t", "short", ["taken title"])


def test_daily_limit_moves_on_without_waiting(monkeypatch):
    limit = errors.APIError(429, {"error": {"code": 429, "message": "GenerateRequestsPerDayPerProject", "status": "R"}})
    ai, calls = client(monkeypatch, limit, '{"value": 1}', '{"value": 1}')
    ai.writer_models = ("w",)
    ai.generate("p", Out, writer=True)
    ai.generate("p", Out)
    assert calls == ["w", "a", "a"] and "daily limit" in ai.unavailable["w"]
