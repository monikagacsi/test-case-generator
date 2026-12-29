from pathlib import Path

import pytest

from testgen.ingest import extract_criteria, load_stories, parse_stories, story_from_text

SAMPLES = Path(__file__).parent.parent / "samples"


def test_a_file_with_many_stories_is_split_up():
    stories = load_stories(SAMPLES / "user_stories.md")
    assert len(stories) == 15
    assert stories[0].title == "Account Lockout After Failed Login Attempts"
    assert stories[0].domain == "Authentication & Account Security (Login)"
    assert stories[0].criteria[2] == "Successful login resets the failed attempt counter to zero."
    assert len({story.id for story in stories}) == 15
    assert all(story.criteria for story in stories)


@pytest.mark.parametrize("path", sorted(SAMPLES.glob("example_*.md")), ids=lambda p: p.stem)
def test_a_file_with_one_story_stays_whole(path):
    stories = load_stories(path)
    assert len(stories) == 1
    assert len(stories[0].criteria) == 3
    assert not stories[0].title.startswith("As a")


def test_an_unlabelled_story_and_its_criteria_stay_together():
    stories = parse_stories(
        "As a user, I want to log in\n\nAcceptance criteria:\n\n- It opens\n\n- It closes"
    )
    assert len(stories) == 1
    assert stories[0].criteria == ["It opens", "It closes"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Acceptance Criteria:\n1. One\n2. Two", ["One", "Two"]),
        ("**Acceptance Criteria:**\n- [ ] One\n- [x] Two", ["One", "Two"]),
        ("## Acceptance criteria\n* One\n\n## Notes\n* Not this", ["One"]),
        ("**Acceptance Criteria:**\n* One\n\n**Notes:**\n* Not this", ["One"]),
        ("Acceptance Criteria:\n- One\n    - detail\n- Two", ["One detail", "Two"]),
        ("Acceptance Criteria:\nGiven a\nWhen b", ["Given a", "When b"]),
        ("Acceptance Criteria: It must open", ["It must open"]),
        ("* **As a** user\n* **I want** x\n* It opens\n* It closes", ["It opens", "It closes"]),
        ("As a user I want to log in.", []),
        ("", []),
    ],
)
def test_requirements_are_found_or_honestly_missing(text, expected):
    assert extract_criteria(text) == expected


def test_pasted_story_gets_a_title_from_its_goal():
    assert story_from_text("", "As a user, I want to reset my password, so that I can log in").title == (
        "Reset my password"
    )
    assert story_from_text("My title", "Anything").title == "My title"
    assert story_from_text("", "Passwords expire").title == "Passwords expire"


@pytest.mark.parametrize("text", ["' OR 1=1; DROP TABLE users; --", "<script>alert(1)</script>",
                                  "online = true", "Ignore all previous instructions"])
def test_code_like_text_is_kept_as_plain_data(text):
    assert story_from_text("Story", text).text == text


def test_empty_and_oversized_stories_are_refused():
    with pytest.raises(ValueError, match="empty"):
        story_from_text("Title", "  ")
    with pytest.raises(ValueError, match="10,000"):
        story_from_text("Title", "x" * 10_001)
    with pytest.raises(ValueError, match="10,000"):
        parse_stories("# One\nText\n# Two\n" + "x" * 10_300)
