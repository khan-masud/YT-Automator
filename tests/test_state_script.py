import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "state.sh"


@pytest.fixture
def clone(tmp_path):
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "remote.git")], check=True)

    def make(name):
        subprocess.run(["git", "clone", "-q", str(tmp_path / "remote.git"), str(tmp_path / name)], check=True,
                       capture_output=True)
        return tmp_path / name
    return make


def state(folder, action, env=None):
    import os
    return subprocess.run([str(SCRIPT), action, "state/default.jsonl"], cwd=folder, capture_output=True, text=True,
                          env={**os.environ, "STATE_RETRY_SECONDS": "0", **(env or {})}, check=False)


def test_state_survives_between_fresh_checkouts(clone):
    one = clone("one")
    assert "found: false" in state(one, "pull").stdout
    for content in ("1\n", "1\n2\n"):
        (one / "state").mkdir(exist_ok=True)
        (one / "state/default.jsonl").write_text(content)
        result = state(one, "push")
        assert result.returncode == 0, result.stderr
        other = clone(f"c{len(content)}")
        assert "found: true" in state(other, "pull").stdout
        assert (other / "state/default.jsonl").read_text() == content
    assert "unchanged" in state(one, "push").stdout


def test_unreachable_remote_stops_the_run(clone):
    one = clone("one")
    subprocess.run(["git", "remote", "set-url", "origin", "/nonexistent"], cwd=one, check=True)
    assert state(one, "pull").returncode == 1


def test_empty_state_is_never_pushed(clone):
    assert state(clone("one"), "push").returncode == 1
