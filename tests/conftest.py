import json
from threading import Event

import pytest

from testgen.providers import ProviderError
from testgen.schema import Category, TestCase as Case
from testgen.storage import Store

STORY = """As a user, I want to lock my account after failed logins, so that it stays safe.

Acceptance Criteria:
- The account locks after 5 wrong passwords.
- A locked account shows a message.
- A successful login resets the counter.
"""


def make_case(title="Login works with a valid password", **changes) -> Case:
    values = {
        "title": title,
        "category": Category.FUNCTIONAL,
        "priority": "high",
        "source_ref": "US-01",
        "preconditions": ["An account exists"],
        "steps": [f"Open the page for {title}", "Submit the form"],
        "expected_results": [f"The page for {title} opens", "The dashboard is displayed"],
        "test_data": {"attempts": 5},
    }
    return Case(**{**values, **changes})


def answer(*titles, criterion=1, **extra) -> str:
    return json.dumps(
        {
            "test_cases": [
                {
                    "title": title,
                    "priority": "high",
                    "criterion": criterion,
                    "preconditions": [],
                    "steps": [{"action": f"Do {title} now", "expected": f"{title} is shown"}],
                    "test_data": [{"name": "attempts", "value": "5"}],
                    **extra,
                }
                for title in titles
            ]
        }
    )


class FakeProvider:
    """Answers like a model would, without any network."""

    name = "Fake"
    model = "fake-1"
    pause_seconds = 0.0
    limit_seconds = None

    def __init__(self, replies=None):
        self.replies = list(replies or [])
        self.prompts = []
        self.schemas = []

    def check(self):
        pass

    def generate(self, prompt, schema, stop: Event):
        self.prompts.append(prompt)
        self.schemas.append(schema)
        reply = self.replies.pop(0) if self.replies else answer(f"Case number {len(self.prompts)}")
        if isinstance(reply, Exception):
            raise reply
        return reply(stop) if callable(reply) else reply


def rate_limit() -> ProviderError:
    return ProviderError("rate_limit", "Fake says you've reached its usage limit for now.")


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data" / "cases.sqlite3")


@pytest.fixture
def group(store):
    group_id = store.create_group(
        title="Lockout", source_ref="US-01", story_text=STORY,
        criteria=["Locks after 5", "Shows a message", "Resets the counter"], origin="Pasted",
    )
    store.add_cases(group_id, [make_case("First case"), make_case("Second different thing")])
    return group_id
