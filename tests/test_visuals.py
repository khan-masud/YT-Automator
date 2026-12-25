from itertools import pairwise
from types import SimpleNamespace

import pytest
from conftest import FakeAI, words_for

from yt_automator.config import FORMATS
from yt_automator.errors import AIError, QualityError
from yt_automator.models import Clip, Shot
from yt_automator.storyboard import Illustrator, add_motion, plan_shots
from yt_automator.visuals import VisualFetcher, build_queries, choose_video_file

SHOTS = [Shot(i * 2, i * 2 + 2, t) for i, t in enumerate(["Octopus hearts pump", "Blue copper blood", "Deep ocean"])]


def test_queries_are_complete_and_never_show_subscribe_buttons():
    ai = FakeAI(Queries={"queries": ["octopus swimming", "youtube subscribe button"]})
    queries = build_queries(ai, SHOTS)
    assert len(queries) == 3 and queries[0] == "octopus swimming"
    assert not any("subscribe" in q for q in queries) and all(queries)
    assert len(build_queries(FakeAI(Queries=AIError("x")), SHOTS)) == 3


def test_smallest_sufficient_file_is_chosen():
    files = [{"width": w, "height": h, "link": str(w)} for w, h in ((2160, 3840), (1080, 1920), (540, 960))]
    assert choose_video_file(files, (1080, 1920))["width"] == 1080
    assert choose_video_file(files[2:], (1080, 1920))["width"] == 540
    assert choose_video_file([], (1080, 1920)) is None


class Session:
    """Pexels with two videos for every query and one oriented photo."""

    def __init__(self, broken=()):
        self.calls, self.broken = [], broken

    def get(self, url, headers=None, params=None, **_):
        self.calls.append((url, headers, params))
        response = SimpleNamespace(status_code=200, raise_for_status=lambda: None, iter_content=lambda _: [b"x" * 2048],
                                   __enter__=None)
        if "videos/search" in url:
            response.json = lambda: {"videos": [
                {"id": i, "duration": d, "user": {"name": f"u{i}"},
                 "video_files": [{"width": 1080, "height": 1920, "link": f"https://cdn/{i}"}]}
                for i, d in ((1, 1), (2, 30))]}
        elif "search" in url:
            response.json = lambda: {"photos": [{"id": 9, "photographer": "p", "src": {"original": "https://cdn/9"}}]}
        elif any(b in url for b in self.broken):
            raise OSError("broken")
        return Response(response)


class Response:
    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def fetch(settings, db, tmp_path, session):
    ai = FakeAI(Queries={"queries": ["a", "b", "c"]})
    return VisualFetcher(settings, db, ai, session).fetch(SHOTS, FORMATS["short"], tmp_path / "clips")


def test_footage_is_not_repeated_and_key_stays_with_the_api(settings, db, tmp_path):
    session = Session()
    clips, assets = fetch(settings, db, tmp_path, session)
    assert assets == ["pexels:video:2", "pexels:video:1", "pexels:photo:9"]  # the long clip is preferred
    assert [c.kind for c in clips] == ["video", "video", "image"]
    photo = next(p for u, _, p in session.calls if "v1/search" in u)
    assert photo["orientation"] == "portrait"
    assert all(h is None for u, h, _ in session.calls if "cdn" in u)


def test_missing_scene_is_filled_and_too_many_fail(settings, db, tmp_path):
    clips, assets = fetch(settings, db, tmp_path, Session(broken=("cdn/9",)))
    assert len(clips) == 3 and len(assets) == 2 and all(c.path for c in clips)
    with pytest.raises(QualityError):
        fetch(settings, db, tmp_path, Session(broken=("cdn/9", "cdn/1")))


def test_shots_follow_phrases_and_cover_everything():
    words = words_for("The octopus has three hearts. Two of them serve the gills, and one stops when it swims away "
                      "from danger every single time it is chased.")
    shots = plan_shots(words, 10.4, 2.4)
    assert shots[0].start == 0 and shots[-1].end == 10.4
    assert all(a.end == b.start for a, b in pairwise(shots))
    assert shots[0].text == "The octopus has three hearts."
    assert all(0.9 < s.end - s.start < 4 for s in shots)


def test_first_transition_needs_three_picture_changes():
    clips = [Clip(p, "image") for p in "aabbccdd"]
    add_motion(clips)
    assert [bool(c.transition) for c in clips] == [False] * 6 + [True, False]
    assert clips[0].move != clips[1].move


class ArtAI(FakeAI):
    def __init__(self, fail=()):
        super().__init__(Storyboard={"recurring_subject": "an octopus", "scenes": [f"scene{i}" for i in range(60)]})
        self.fail, self.images = fail, []

    def generate_image(self, prompt, model, aspect_ratio):
        self.images.append(prompt)
        if any(prompt.startswith(f"scene{i}\n") for i in self.fail):
            raise AIError("no")
        return b"png"


def test_pictures_respect_the_budget(settings, tmp_path):
    shots = [Shot(i, i + 1, f"t{i}") for i in range(25)]
    ai = ArtAI(fail=(3,))
    clips = Illustrator(settings, ai).illustrate(shots, FORMATS["short"], tmp_path, 0)
    assert len(ai.images) == settings.ai_images_short == 10
    assert len(clips) == 25 and len({c.path for c in clips}) == 9
    assert clips[0].path != clips[1].path  # the hook changes picture at once


def test_no_image_access_costs_one_request(settings, tmp_path):
    ai = ArtAI(fail=range(60))
    with pytest.raises(AIError):
        Illustrator(settings, ai).illustrate(SHOTS, FORMATS["short"], tmp_path, 0)
    assert len(ai.images) == 1
