import csv
import io
import json
import time
from threading import Event

import pytest
from fastapi.testclient import TestClient

from conftest import STORY, FakeProvider, answer, make_case, rate_limit
from testgen.schema import Status
from testgen.server import create_app
from testgen.storage import Store

BASE = "http://127.0.0.1:8321"


class App:
    """The running app, with a fake AI behind it."""

    def __init__(self, folder):
        self.provider = FakeProvider()
        self.asked_for = []

        def factory(settings, name, model):
            self.asked_for.append((name, model))
            return self.provider

        self.app = create_app(folder / "cases.sqlite3", folder / ".env", provider_factory=factory)
        self.store: Store = self.app.state.store
        self.http = TestClient(self.app, base_url=BASE, raise_server_exceptions=False)
        self.http.headers["X-Session-Token"] = self.app.state.token

    def __getattr__(self, name):
        return getattr(self.http, name)

    def finish(self):
        for _ in range(300):
            job = self.get("/api/job").json()["job"]
            if job["state"] not in ("running", "stopping"):
                return job
            time.sleep(0.01)
        raise AssertionError("The job never finished")

    def make(self, **changes):
        response = self.post("/api/generate", json={
            "kind": "text", "title": "Lockout", "content": STORY, "provider": "ollama", **changes})
        assert response.status_code == 200, response.text
        self.finish()
        return self.store.groups()[0].id


@pytest.fixture
def app(tmp_path):
    return App(tmp_path)


# Protections


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8321", "127.0.0.1.evil.example",
                                  "192.168.1.4:8321", ""])
def test_other_host_names_are_refused(app, host):
    for path in ("/", "/api/home", "/static/app.js"):
        assert app.get(path, headers={"Host": host}).status_code == 403


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:9999",
                                    "https://127.0.0.1:8321"])
def test_other_websites_are_refused(app, origin):
    assert app.post("/api/backup", headers={"Origin": origin}).status_code == 403


def test_every_api_address_needs_the_session_token(app):
    routes = [(m, r.path) for r in app.app.routes if r.path.startswith("/api/") for m in r.methods]
    assert len(routes) > 25
    for method, path in routes:
        for token in ({}, {"X-Session-Token": "wrong"}, {"X-Session-Token": "é".encode()}):
            client = TestClient(app.app, base_url=BASE)
            assert client.request(method, path, headers=token).status_code == 401, path


def test_pages_carry_strict_headers_and_load_nothing_from_outside(app):
    for path in ("/", "/review/anything", "/privacy", "/static/app.js"):
        response = app.get(path)
        assert response.status_code == 200
        policy = response.headers["Content-Security-Policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy and "http" not in policy
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Cache-Control"] == "no-store"
        assert "Access-Control-Allow-Origin" not in response.headers


def test_oversized_requests_are_refused_before_they_are_read(app):
    assert app.post("/api/inspect", content=b"x" * 3_000_001).status_code == 413
    assert app.post("/api/inspect", content=iter([b"x"])).status_code == 411


def test_keys_are_never_sent_back(app):
    secret = "sk-ant-very-secret-key"
    texts = [app.post("/api/models/claude/key", json={"key": secret}).text]
    texts.append(app.post("/api/models/claude/key", json={"key": secret, "extra": 1}).text)
    texts.append(app.post("/api/models/claude/key", json={"key": [secret]}).text)
    texts += [app.get(path).text for path in ("/", "/api/models", "/api/home", "/api/data")]
    assert app.get("/api/models").json()["providers"][2]["has_key"]
    assert not any(secret in text for text in texts)
    assert secret.encode() not in app.post("/api/backup").content
    app.delete("/api/models/claude/key")
    assert not app.get("/api/models").json()["providers"][2]["has_key"]


def test_files_outside_the_app_cannot_be_read(app):
    for path in ("/static/../server.py", "/static/%2e%2e/server.py", "/.env", "/static/..%2f.env"):
        assert app.get(path).status_code == 404


# Reading what the user gives


def test_inspecting_sends_nothing_to_an_ai(app):
    found = app.post("/api/inspect", json={"kind": "text", "content": STORY}).json()
    assert len(found["items"][0]["criteria"]) == 3
    assert found["title"] == "Lock my account after failed logins"
    assert app.asked_for == [] and app.store.groups() == []


@pytest.mark.parametrize("body,message", [
    ({"kind": "text", "content": "  "}, "Add a story first"),
    ({"kind": "markdown", "content": ""}, "empty"),
    ({"kind": "openapi", "content": "hello"}, "mapping"),
    ({"kind": "openapi", "content": "swagger: '2.0'"}, "3.x"),
    ({"kind": "text", "content": "x" * 10_001}, "10,000"),
])
def test_unusable_input_is_explained(app, body, message):
    response = app.post("/api/inspect", json=body)
    assert response.status_code == 400 and message in response.json()["error"]


# Generating


def test_generating_from_a_pasted_story(app):
    group = app.make(count=4)
    view = app.get(f"/api/groups/{group}").json()
    assert view["group"]["title"] == "Lockout" and view["group"]["origin"] == "Pasted"
    assert len(view["cases"]) == 4
    assert view["cases"][0]["steps"][0]["expected"] == "Case number 1 is shown"
    home = app.get("/api/home").json()
    assert (home["waiting"], home["waiting_stories"]) == (4, 1)


def test_only_the_chosen_stories_and_types_are_used(app):
    content = "# US-01: First story\nOne\n# US-02: Second story\nTwo"
    app.make(kind="markdown", content=content, selected=["US-02"], types=["edge"], count=1,
             filename="stories.md")
    assert [(g.title, g.origin) for g in app.store.groups()] == [("Second story", "stories.md")]
    assert [c.test_case.category.value for c in app.store.cases()] == ["edge"]


def test_only_the_chosen_endpoints_are_used(app):
    from test_generate import PETSTORE

    app.make(kind="openapi", content=PETSTORE.read_text(), selected=["DELETE /pets/{petId}"])
    assert [c.test_case.api.method for c in app.store.cases()] == ["DELETE"]


@pytest.mark.parametrize("change,message", [
    ({"types": []}, "type of test"), ({"types": ["api"]}, "type of test"),
    ({"kind": "markdown", "content": "# A one\nx\n# B two\ny", "selected": ["nope"]}, "one story"),
])
def test_choosing_nothing_is_explained(app, change, message):
    body = {"kind": "text", "content": STORY, "provider": "ollama", **change}
    response = app.post("/api/generate", json=body)
    assert response.status_code == 400 and message in response.json()["error"]


def test_nothing_goes_to_a_cloud_until_the_user_agrees_once(app):
    body = {"kind": "text", "content": STORY, "provider": "gemini"}
    refused = app.post("/api/generate", json=body)
    assert refused.status_code == 428 and refused.json()["receiver"] == "Google"
    assert app.asked_for == []
    assert app.post("/api/generate", json={**body, "consent": True}).status_code == 200
    app.finish()
    assert app.post("/api/generate", json=body).status_code == 200
    app.finish()
    # Agreeing to one company says nothing about another.
    assert app.post("/api/generate", json={**body, "provider": "claude"}).status_code == 428


def test_no_model_chosen_yet(app):
    response = app.post("/api/generate", json={"kind": "text", "content": STORY})
    assert response.status_code == 409 and response.json()["kind"] == "no_model"


def test_a_failed_model_is_never_replaced_silently(app):
    app.provider.replies = [answer("Kept case"), rate_limit()]
    app.make()
    job = app.get("/api/job").json()["job"]
    assert job["state"] == "failed" and job["error"]["kind"] == "rate_limit"
    assert (job["created"], job["unfinished"]) == (1, 3)
    assert app.asked_for == [("ollama", "phi4-mini")]
    assert app.post("/api/job/continue", json={"provider": "claude"}).status_code == 428
    app.post("/api/job/continue", json={"provider": "claude", "consent": True})
    assert app.finish()["state"] == "finished"
    assert len(app.store.groups()) == 1 and len(app.store.cases()) == 4


def test_only_one_run_at_a_time_and_it_can_be_stopped(app):
    from testgen.providers import Stopped

    started = Event()

    def slow(stop):
        started.set()
        assert stop.wait(5)
        raise Stopped

    app.provider.replies = [slow]
    body = {"kind": "text", "content": STORY, "provider": "ollama"}
    app.post("/api/generate", json=body)
    assert started.wait(5)
    assert app.post("/api/generate", json=body).status_code == 409
    assert app.post("/api/job/continue", json={"provider": "ollama"}).status_code == 409
    assert app.post("/api/erase-everything", json={"confirm": "delete everything"}).status_code == 409
    assert app.post("/api/restore", content=b"x").status_code == 409
    app.post("/api/job/stop")
    assert app.finish()["state"] == "stopped"


def test_filling_a_gap_from_the_coverage_map(app):
    group = app.make(types=["functional"], count=1)
    body = {"type": "negative", "criterion": 2, "provider": "ollama"}
    assert app.post(f"/api/groups/{group}/generate", json=body).status_code == 200
    app.finish()
    assert app.get(f"/api/groups/{group}").json()["cases"][-1]["criterion"] == 2
    assert app.post(f"/api/groups/{group}/generate", json={**body, "type": "api"}).status_code == 400


# Reviewing


@pytest.fixture
def case(app):
    group = app.make(types=["functional"], count=1)
    return app.get(f"/api/groups/{group}").json()["cases"][0]


def test_accept_edit_and_undo(app, case):
    url = f"/api/cases/{case['id']}"
    assert app.post(f"{url}/status", json={"status": "accepted"}).json()["status"] == "accepted"
    edited = app.put(url, json={**case, "title": "My own title"}).json()
    assert (edited["title"], edited["edited"], edited["status"]) == ("My own title", True, "pending")
    undone = app.post(f"{url}/undo").json()
    assert (undone["title"], undone["status"]) == (case["title"], "accepted")


@pytest.mark.parametrize("change,message", [
    ({"title": "abc"}, "title"), ({"steps": []}, "at least one step"),
    ({"steps": [{"action": " ", "expected": "Something"}]}, "Step 1 is empty"),
    ({"steps": [{"action": "Go", "expected": "ok"}]}, "after step 1"),
    ({"test_data": [{"name": "", "value": "1"}]}, "a name"),
    ({"test_data": [{"name": "a", "value": "1"}, {"name": "a ", "value": "2"}]}, "same name"),
])
def test_edits_that_break_a_case_are_explained(app, case, change, message):
    response = app.put(f"/api/cases/{case['id']}", json={**case, **change})
    assert response.status_code == 400 and message in response.json()["error"]
    assert not app.store.cases()[0].manually_edited


def test_unchanged_test_data_keeps_its_type(app, group_with_number):
    case = app.get(f"/api/groups/{group_with_number}").json()["cases"][0]
    assert case["test_data"] == [{"name": "attempts", "value": "5"}]
    app.put(f"/api/cases/{case['id']}", json={**case, "title": "Another title"})
    assert app.store.cases()[0].test_case.test_data == {"attempts": 5}


@pytest.fixture
def group_with_number(app):
    from conftest import make_case

    group = app.store.create_group(title="Numbers", source_ref="US-01")
    app.store.add_cases(group, [make_case()])
    return group


def test_missing_items_are_reported(app):
    for method, path, body in [
        ("GET", "/api/groups/none", None), ("DELETE", "/api/groups/none", None),
        ("POST", "/api/cases/TC-999/status", {"status": "accepted"}),
        ("POST", "/api/cases/junk/undo", None), ("DELETE", "/api/cases/TC-999", None),
        ("POST", "/api/trash/restore", {"kind": "case", "id": "TC-999"}),
    ]:
        assert app.request(method, path, json=body).status_code == 404, path


def test_library_search_looks_inside_stories_and_cases(app, case):
    search = lambda q: len(app.get("/api/groups", params={"q": q}).json()["groups"])
    assert search("LOCKOUT") == search("case number") == search(case["id"]) == 1
    assert search("wrong passwords lockout") == 1
    assert search("banana") == search("lockout banana") == 0


def test_delete_restore_and_erase(app, case):
    app.delete(f"/api/cases/{case['id']}")
    app.delete(f"/api/groups/{case['group_id']}")
    items = app.get("/api/trash").json()["items"]
    assert [i["kind"] for i in items] == ["story"]
    app.post("/api/trash/restore", json={"kind": "story", "id": case["group_id"]})
    items = app.get("/api/trash").json()["items"]
    assert [i["kind"] for i in items] == ["case"]
    app.post("/api/trash/erase", json={"kind": "case", "id": case["id"]})
    assert app.get("/api/trash").json()["items"] == []


# Export, analysis and data


def test_exporting_marks_cases_so_deleting_them_needs_no_warning(app, case):
    body = {"group_ids": [case["group_id"]], "format": "csv"}
    assert app.post("/api/export", json=body).status_code == 400
    app.post(f"/api/cases/{case['id']}/status", json={"status": "accepted"})
    assert app.get("/api/home").json()["ready_to_export"] == 1
    text = app.post("/api/export", json=body).content.decode("utf-8-sig")
    assert next(csv.DictReader(io.StringIO(text)))["Title"] == case["title"]
    assert app.get("/api/home").json()["ready_to_export"] == 0
    exported = json.loads(app.post("/api/export", json={**body, "format": "json"}).text)
    assert exported[0]["test_cases"][0]["id"] == case["id"]


def test_analysis_counts_what_happened(app, case):
    app.post(f"/api/cases/{case['id']}/status", json={"status": "rejected"})
    result = app.get("/api/analysis", params={"range": "8w"}).json()
    assert result["totals"]["rejected"] == result["bars"][-1]["rejected"] == 1
    assert app.get("/api/analysis", params={"range": "x"}).status_code == 400


def test_backup_and_restore_through_the_app(app, case):
    content = app.post("/api/backup").content
    assert app.get("/api/home").json()["last_backup_at"]
    app.delete(f"/api/groups/{case['group_id']}")
    assert app.post("/api/restore", content=b"not a backup").status_code == 400
    assert app.post("/api/restore", content=content).json() == {"stories": 1}


def test_erasing_everything_needs_the_exact_words(app, case):
    data = app.get("/api/data").json()
    assert (data["stories"], data["cases"]) == (1, 1)
    assert app.post("/api/erase-everything", json={"confirm": "yes"}).status_code == 400
    assert len(app.store.groups()) == 1
    assert app.post("/api/erase-everything", json={"confirm": data["phrase"]}).status_code == 200
    assert app.get("/api/data").json()["cases"] == 0


def test_choosing_a_default_model(app):
    chosen = app.post("/api/models/choose", json={"provider": "claude", "model": "claude-sonnet-5-6"})
    assert chosen.json()["default"] == "claude"
    assert app.post("/api/models/choose", json={"provider": "x"}).status_code == 400
    assert app.post("/api/models/claude/test").json() == {"ok": True}


def test_home_counts_requirements_without_a_test(app):
    def story(title, *cases):
        group = app.store.create_group(title=title, source_ref="US", story_text="x",
                                       criteria=["One", "Two", "Three"])
        app.store.add_cases(group, [make_case(f"{title} {n}", criterion=c)
                                    for n, c in enumerate(cases)])

    story("Some covered", 1, 1, 2)
    story("Never linked", None, None)
    recent = {g["title"]: g["untested"] for g in app.get("/api/home").json()["recent"]}
    assert recent == {"Some covered": 1, "Never linked": 0}


def test_home_lists_stories_to_review_first(app):
    for number in range(7):
        group = app.store.create_group(title=f"Story {number}", source_ref="US", story_text="x")
        app.store.add_cases(group, [make_case(f"Case number {number}")])
    for item in app.store.cases():
        if item.test_case.title != "Case number 0":
            app.store.set_status(item.id, Status.ACCEPTED)
    recent = [g["title"] for g in app.get("/api/home").json()["recent"]]
    assert recent == ["Story 0", "Story 6", "Story 5", "Story 4", "Story 3"]
