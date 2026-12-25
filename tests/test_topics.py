import pytest
from conftest import FakeAI

from yt_automator.errors import NoUniqueTopicError
from yt_automator.topics import DuplicateIndex, TopicSelector, pick_categories

# Titles taken from the production logs of v1.
PAST = [
    "The Hidden Chemistry of Bread That Secretly Shaped Human Civilization",
    "The Hidden Palynology of Ancient Lake Sediments That Secretly Reconstructs the Lost Botanical Landscapes "
    "of Prehistoric Eras",
    "Why Your Ears Automatically Separate Individual Voices in a Crowded Room",
    "Why Your Bones Are Technically Stronger Than Concrete",
    "Why the human brain uses 20% of total body energy",
    "Why Your Tears Change Shape Based on Whether You Are Sad, Happy, or Cutting an Onion",
    "The Hidden Neurochemistry of Music That Secretly Rewires the Human Emotional Landscape",
    "Why Your Brain Automatically Erases the Sound of Your Own Blinking Every Time Your Eyelids Close",
]


@pytest.mark.parametrize("title", [
    "Why Your Ears Automatically Separate Background Noise From a Single Voice in a Crowded Room",
    "Why Your Bones Are Automatically Stronger Than Concrete Yet Weigh Less Than Steel",
    "Your Brain Burns 20% of Your Body's Energy",
    "The Hidden Neurochemistry of Music That Secretly Rewires the Human Brain",
    "Why your tears look different when you are sad or cutting an onion",
])
def test_same_subject_is_a_duplicate(title):
    assert DuplicateIndex(PAST).match(title)


@pytest.mark.parametrize("title", [
    "The Hidden Geology of Salt That Secretly Shaped Human Civilization",
    "The Hidden Micromorphology of Ancient Ceramic Sherds That Secretly Reconstructs the Lost Trade Networks of "
    "Prehistoric Civilizations",
    "The Hidden Glaciology of Ancient Ice Cores That Secretly Records the Atmospheric History of Prehistoric Eras",
    "Why Your Stomach Acid Is Strong Enough to Dissolve Razor Blades",
    "How trees communicate through fungi networks",
])
def test_same_template_with_another_subject_is_not_a_duplicate(title):
    assert DuplicateIndex(PAST).match(title) is None


def test_categories_rotate():
    history = [{"category": "space"}, {"category": "food"}, {"category": "space"}]
    assert pick_categories(("space", "food", "history"), history, 3) == ["history", "food", "space"]


def ideas(*titles, category="food"):
    return {"topics": [{"title": t, "category": category} for t in titles]}


def test_selector_skips_duplicates_and_overused_openings(settings, db, record):
    record("Why Your Bones Are Technically Stronger Than Concrete")
    record("Why Your Nose Runs When It Is Cold")
    ai = FakeAI(TopicIdeas=ideas("Why Your Hair Stops Growing", "Bones are stronger than concrete",
                                 "Honey found in tombs is still edible"), DuplicateIndexes={"duplicate_indexes": []})
    topic = TopicSelector(settings, db, ai).select("short")
    assert (topic.title, topic.category) == ("Honey found in tombs is still edible", "food")
    assert "Do not start any topic with: why your" in ai.prompts[0][1]


def test_selector_never_falls_back_to_an_old_topic(settings, db, record):
    record("The engineering marvels of the Roman aqueducts", "long")
    ai = FakeAI(TopicIdeas=ideas("Engineering of Roman aqueducts"), DuplicateIndexes={"duplicate_indexes": []})
    with pytest.raises(NoUniqueTopicError):
        TopicSelector(settings, db, ai).select("long")


def test_semantic_duplicates_are_removed(settings, db, record):
    record("An octopus has three hearts")
    ai = FakeAI(TopicIdeas=ideas("Cephalopods pump blood with 3 organs", "Bananas are slightly radioactive"),
                DuplicateIndexes={"duplicate_indexes": [0]})
    assert TopicSelector(settings, db, ai).select("short").title == "Bananas are slightly radioactive"
