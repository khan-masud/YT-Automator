import base64
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace

import pytest
from conftest import FakeAI, words_for

from yt_automator.config import FORMATS
from yt_automator.errors import AIError, QualityError
from yt_automator.images import DAILY_NEURONS, SIZES, ImageClient, neurons
from yt_automator.models import Clip, Shot
from yt_automator.storyboard import Illustrator, Scene, add_motion, overused_subjects, plan_shots
from yt_automator.visuals import VisualFetcher, build_queries, choose_video_file

SHOTS = [Shot(i * 2, i * 2 + 2, t) for i, t in enumerate(["Octopus hearts pump", "Blue copper blood", "Deep ocean"])]


def plan(*queries, source="stock"):
    return {"shots": [{"source": source, "query": q} for q in queries]}


def test_queries_are_complete_and_never_show_subscribe_buttons():
    ai = FakeAI(Queries=plan("octopus swimming", "youtube subscribe button"))
    queries = build_queries(ai, SHOTS)
    assert len(queries) == 3 and queries[0].query == "octopus swimming"
    assert not any("subscribe" in q.query for q in queries) and all(q.query for q in queries)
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
        elif "commons" in url:
            def page(number, licence, size=2000):
                return {"pageid": number, "index": number, "imageinfo": [{
                    "url": "https://cdn/o", "thumburl": f"https://cdn/w{number}", "mime": "image/jpeg", "width": size,
                    "height": size, "descriptionurl": f"https://c/{number}", "extmetadata": {
                        "LicenseShortName": {"value": licence}, "Artist": {"value": "<a href='x'>Jo &amp; Al</a>"}}}]}
            response.json = lambda: {"query": {"pages": [
                page(4, "CC BY 4.0"), page(1, "CC BY-SA 4.0"), page(2, "Public domain", 300), page(3, "CC BY-NC 2.0")]}}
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


def fetch(settings, db, tmp_path, session, source="stock"):
    ai = FakeAI(Queries=plan("a", "b", "c", source=source))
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


def test_pictures_change_fast_without_punctuation():
    shots = plan_shots(words_for("word " * 100), 40, 2.4)
    lengths = [s.end - s.start for s in shots]
    assert max(lengths) <= 2.4 * 1.3 and max(lengths[:2]) <= 2.4


def test_storyboard_with_one_repeated_subject_is_redone(settings, tmp_path):
    def board(subject):
        return {"scenes": [{"subject": subject.format(i), "picture": "p"} for i in range(6)]}

    art = Art()
    art.ai = FakeAI(Storyboard=[board("golden helix {}"), board("thing{}")])
    shots = [Shot(i, i + 1, "t") for i in range(6)]
    Illustrator(settings, art.ai, art).illustrate(shots, FORMATS["short"], tmp_path, 0, "Why hands matter")
    assert "again and again: " in art.ai.prompts[1][1] and "helix" in art.ai.prompts[1][1]
    assert "thing0" in art.prompts[0]


def test_the_topic_itself_may_be_shown_often():
    scenes = [Scene(subject="open hand", picture="p")] * 6
    assert overused_subjects(scenes, "Why hands matter") == ["open"]


def test_first_transition_needs_three_picture_changes():
    clips = [Clip(p, "image") for p in "aabbccdd"]
    add_motion(clips)
    assert [bool(c.transition) for c in clips] == [False] * 6 + [True, False]
    assert clips[0].move != clips[1].move


def test_archive_uses_only_free_licences_and_credits_the_author(settings, db, tmp_path):
    clips, assets = fetch(settings, db, tmp_path, Session(), "archive")
    assert assets[0] == "commons:4" and clips[0].fit
    assert clips[0].credit == "Jo & Al (CC BY 4.0, https://c/4)"


class Art:
    def __init__(self, fail=()):
        self.fail, self.prompts = fail, []
        self.ai = FakeAI(Storyboard={"scenes": [
            {"subject": f"thing{i}", "picture": f"scene{i}"} for i in range(60)]})

    def generate(self, prompt, aspect_ratio):
        self.prompts.append(prompt)
        if any(prompt.startswith(f"scene{i}\n") for i in self.fail):
            raise AIError("no")
        return b"png"


def test_pictures_respect_the_budget(settings, tmp_path):
    shots = [Shot(i, i + 1, f"t{i}") for i in range(25)]
    art = Art(fail=(3,))
    clips = Illustrator(settings, art.ai, art).illustrate(shots, FORMATS["short"], tmp_path, 0, "Why hands matter")
    assert len(art.prompts) == settings.ai_images_short
    assert len(clips) == 25 and len({c.path for c in clips}) == settings.ai_images_short - 1
    assert clips[0].path != clips[1].path  # the hook changes picture at once


def test_refused_pictures_cost_one_request(settings, tmp_path):
    art = Art(fail=range(60))
    with pytest.raises(AIError):
        Illustrator(settings, art.ai, art).illustrate(SHOTS, FORMATS["short"], tmp_path, 0, "Why hands matter")
    assert len(art.prompts) == 1


def test_default_budget_fits_the_free_allowance(settings):
    used = settings.ai_images_short * neurons(SIZES["9:16"]) + settings.ai_images_long * neurons(SIZES["16:9"])
    assert used <= DAILY_NEURONS < 10_000


def test_picture_request_stops_at_the_free_allowance(settings, db):
    sent = []

    def post(url, headers, timeout, files):
        sent.append((url, files))
        return SimpleNamespace(ok=True, headers={}, json=lambda: {
            "result": {"image": base64.b64encode(b"p" * 2000).decode()}})

    client = ImageClient(replace(settings, cloudflare_account_id="a" * 32), db, SimpleNamespace(post=post))
    assert client.generate("x", "9:16") == b"p" * 2000
    assert sent[0][1]["width"] == (None, "768") and "/ai/run/@cf/" in sent[0][0]
    assert db.reserve_neurons(DAILY_NEURONS - 2 * neurons(SIZES["9:16"]) + 1, DAILY_NEURONS)
    with pytest.raises(AIError, match="allowance"):
        client.generate("x", "9:16")
    assert len(sent) == 1
