import pytest

from yt_automator import config
from yt_automator.config import load_settings
from yt_automator.errors import ConfigError


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    (tmp_path / "channels").mkdir()
    return tmp_path


def env(tmp_path, **extra):
    folders = {f"{name}_DIR": str(tmp_path / name) for name in ("OUTPUT", "LOGS", "DATA")}
    return folders | extra


def test_empty_variables_mean_default(base):
    s = load_settings(env=env(base, GEMINI_MODELS="", DAILY_SHORTS_COUNT=" ", APPROVAL_MODE=""))
    assert s.shorts_count == 1 and s.gemini_models[0] == "gemini-3.5-flash-lite" and not s.approval_mode
    assert not s.draws_pictures  # works without any optional account


def test_profile_is_overridden_by_environment(base):
    (base / "channels" / "bangla.toml").write_text('language = "Bangla"\nniche = "a"\ntts_voices = ["x", "y"]\n')
    s = load_settings("bangla", env(base, CHANNEL_NICHE="b"))
    assert (s.language, s.niche, s.tts_voices) == ("Bangla", "b", ("x", "y"))
    assert s.db_file.name == "bangla.db"


@pytest.mark.parametrize("values", [
    {"YOUTUBE_PRIVACY_STATUS": "hidden"}, {"DAILY_SHORTS_COUNT": "many"}, {"DAILY_SHORTS_COUNT": "-1"},
    {"APPROVAL_MODE": "maybe"}, {"PUBLISH_TIME": "25:00"}, {"PUBLISH_TIME": "10:00", "PUBLISH_TIMEZONE": "Mars/X"},
    {"VISUAL_MODE": "video"}, {"VISUAL_MODE": "ai"}, {"CLOUDFLARE_ACCOUNT_ID": "../x"},
    {"TTS_RATE": "fast"}, {"CHANNEL": "../etc"}, {"CHANNEL": "missing"},
])
def test_invalid_settings_are_rejected(base, values):
    with pytest.raises(ConfigError):
        load_settings(env=env(base, **values))


def test_secrets_are_refused_in_profiles_and_hidden_in_repr(base):
    (base / "channels" / "x.toml").write_text('gemini_api_key = "k"\n')
    with pytest.raises(ConfigError, match="secret"):
        load_settings("x", env(base))
    assert "topsecret" not in repr(load_settings(env=env(base, GEMINI_API_KEY="topsecret")))
