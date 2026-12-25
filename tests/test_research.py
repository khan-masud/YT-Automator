from types import SimpleNamespace

import requests
from conftest import FakeAI

from yt_automator.research import Researcher


def session(handler):
    def get(url, params=None, timeout=None):
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: handler(url, params or {}))
    return SimpleNamespace(get=get)


def test_relevant_articles_are_returned_without_reference_lists():
    def handler(url, params):
        if params.get("list") == "search":
            return {"query": {"search": [{"title": params["srsearch"]}]}}
        return {"query": {"pages": [{"title": params["titles"], "extract": "fact " * 100 + "\nReferences\njunk"}]}}

    ai = FakeAI(SearchTerms={"article_titles": ["Honey", "Rome"]}, RelevantSources={"relevant_indexes": [0]})
    sources = Researcher(ai, session(handler)).research("honey")
    assert [s.title for s in sources] == ["Honey"] and "junk" not in sources[0].text


def test_offline_wikipedia_does_not_stop_the_video():
    def handler(url, params):
        raise requests.ConnectionError

    researcher = Researcher(FakeAI(SearchTerms={"article_titles": ["Honey"]}), session(handler))
    assert researcher.research("honey") == [] and researcher.popular_subjects() == []


def test_popular_subjects_skip_technical_pages():
    data = {"items": [{"articles": [{"article": a} for a in ("Main_Page", "Special:Search", "Black_hole")]}]}
    assert Researcher(FakeAI(), session(lambda *_: data)).popular_subjects() == ["Black hole"]
