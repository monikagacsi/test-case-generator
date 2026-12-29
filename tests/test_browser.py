"""The whole app in a real browser, with a fake AI. Run: playwright install chromium"""

import csv
import re
import socket
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect, sync_playwright

from conftest import STORY, FakeProvider, answer, make_case, rate_limit
from testgen.schema import Status
from testgen.server import create_app

PAGES = ["/", "/generate", "/review", "/review?view=coverage", "/library",
         "/library?show=deleted", "/export", "/analysis", "/models", "/privacy"]


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as play:
        running = play.chromium.launch()
        yield running
        running.close()


class Site:
    def __init__(self, folder):
        self.provider = FakeProvider()
        self.asked = []
        self.app = create_app(folder / "cases.sqlite3", folder / ".env",
                              provider_factory=self.choose)
        self.store = self.app.state.store
        self.env = folder / ".env"
        self.socket = socket.socket()
        self.socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.app, log_level="error"))
        self.thread = Thread(target=self.server.run, kwargs={"sockets": [self.socket]})

    def choose(self, settings, name, model):
        self.asked.append((name, model))
        return self.provider

    def with_cases(self):
        group = self.store.create_group(
            title="Account lockout", source_ref="US-01", story_text=STORY, origin="Pasted",
            criteria=["It locks after 5 tries", "It shows a message", "Login resets the counter"])
        self.store.add_cases(group, [
            make_case("Lock after five tries", criterion=1),
            make_case("Show the locked message", criterion=2, category="negative",
                      preconditions=["Assumption: the message is in English"]),
            make_case("Reset the counter", criterion=3, category="edge"),
        ])
        return group

    def with_gemini(self):
        self.env.write_text("LLM_PROVIDER=gemini\nLLM_API_KEY=not-a-real-key-123\n")


@pytest.fixture
def site(tmp_path):
    running = Site(tmp_path)
    running.thread.start()
    yield running
    running.server.should_exit = True
    running.thread.join(5)


@pytest.fixture
def page(browser, site):
    context = browser.new_context(viewport={"width": 1280, "height": 800}, base_url=site.url)
    page = context.new_page()
    page.set_default_timeout(5000)
    problems, outside = [], []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda m: problems.append(m.text)
            if m.type == "error" and "status of" not in m.text else None)
    page.on("request", lambda r: outside.append(r.url)
            if not r.url.startswith((site.url, "blob:", "data:")) else None)
    yield page
    context.close()
    assert problems == [], "The browser reported errors"
    assert outside == [], "The page contacted another server"


def eventually(check):
    for _ in range(100):
        if check():
            return
        time.sleep(0.05)
    assert check()


def toast(page, text):
    expect(page.locator("#toasts")).to_contain_text(text)


# From first start to first cases


def test_first_run_guides_to_a_model_and_a_sample(page):
    page.goto("/")
    expect(page.get_by_role("heading", level=1)).to_have_text("Turn a user story into test cases")
    page.get_by_role("link", name="Set up").click()
    card = page.locator("#card-gemini")
    card.get_by_label("API key").fill("not-a-real-key-123")
    card.get_by_role("button", name="Save key").click()
    expect(card).to_contain_text("Key saved on this computer")
    assert "not-a-real-key-123" not in page.content()
    page.get_by_role("link", name="Home").click()
    page.get_by_role("link", name="Try a sample").click()
    expect(page.locator("#found")).to_contain_text("3 requirements found")
    expect(page.locator("#start")).to_be_enabled()


def test_generate_asks_once_before_sharing_then_shows_the_cases(page, site):
    site.with_gemini()
    page.goto("/generate")
    page.get_by_label("User story").fill(STORY)
    page.locator("#start").click()
    question = page.get_by_role("dialog")
    expect(question).to_contain_text("Google may use what you send")
    question.get_by_role("button", name="Cancel").click()
    assert site.provider.prompts == [] and page.get_by_label("User story").input_value() == STORY
    page.locator("#start").click()
    question.get_by_role("button", name="Send to Google").click()
    expect(page.locator("#job")).to_contain_text("Test cases are ready")
    page.get_by_role("button", name="Review them").click()
    expect(page.locator(".queue li")).to_have_count(4)
    page.get_by_role("link", name="Generate").click()
    page.get_by_label("User story").fill(STORY)
    page.locator("#start").click()
    expect(page.locator("#job")).to_contain_text("Test cases are ready")
    assert len(site.store.groups()) == 2


def test_a_failure_keeps_finished_cases_and_offers_to_continue(page, site):
    site.with_gemini()
    site.provider.replies = [answer("A finished case"), rate_limit()]
    page.goto("/generate?sample=1")
    page.locator("#start").click()
    page.get_by_role("button", name="Send to Google").click()
    panel = page.locator("#job")
    expect(panel).to_contain_text("usage limit")
    expect(panel).to_contain_text("1 case saved, 3 parts not finished")
    panel.get_by_role("button", name="Continue").click()
    page.get_by_label("Use this model").select_option(label="Gemini (gemini-3.5-flash-lite)")
    page.get_by_role("dialog").get_by_role("button", name="Continue").click()
    expect(panel).to_contain_text("4 cases saved")
    assert site.asked[-1] == ("gemini", "gemini-3.5-flash-lite")
    expect(panel).not_to_contain_text("null")


def test_stop_keeps_what_is_finished(page, site):
    from testgen.providers import Stopped

    def slow(stop):
        assert stop.wait(5)
        raise Stopped

    site.with_gemini()
    site.provider.replies = [answer("A finished case"), slow]
    page.goto("/generate?sample=1")
    page.locator("#start").click()
    page.get_by_role("button", name="Send to Google").click()
    page.locator("#job").get_by_role("button", name="Stop").click()
    expect(page.locator("#job")).to_contain_text("1 case saved, 3 parts not finished")


def test_uploading_files(page, site, tmp_path):
    from test_generate import PETSTORE

    site.with_gemini()
    page.goto("/generate")
    page.get_by_role("button", name="Upload a file").click()
    page.locator("#file").set_input_files(PETSTORE.parent / "user_stories.md")
    expect(page.locator("#found")).to_contain_text("15 stories found")
    page.get_by_role("button", name="Choose none").click()
    expect(page.locator("#start")).to_be_disabled()
    page.locator("#found input").first.check()
    expect(page.locator("#start")).to_be_enabled()
    page.locator("#file").set_input_files(PETSTORE)
    expect(page.locator("#found")).to_contain_text("4 endpoints found")
    broken = tmp_path / "photo.md"
    broken.write_bytes(b"\xff\xfe\x00\x81")
    page.locator("#file").set_input_files(broken)
    expect(page.get_by_text("isn't plain text")).to_be_visible()


# Reviewing


def test_accept_moves_to_the_next_case_and_can_be_undone(page, site):
    site.with_cases()
    page.goto("/review")
    page.get_by_role("button", name="Accept").click()
    expect(page.locator(".case-title")).to_contain_text("Show the locked message")
    expect(page.locator("#left")).to_have_text("2 of 3 to review")
    expect(page.locator("#waiting")).to_contain_text("2")
    message, accept = (page.locator(name).bounding_box() for name in (".toast", "#accept"))
    assert message["y"] + message["height"] <= accept["y"], "The message covers the buttons"
    page.locator("#toasts").get_by_role("button", name="Undo").click()
    expect(page.locator(".case-title")).to_contain_text("Lock after five tries")
    expect(page.locator("#left")).to_have_text("3 of 3 to review")


def test_keyboard_shortcuts_work_but_never_while_typing(page, site):
    site.with_cases()
    page.goto("/review")
    title = page.locator(".case-title")
    expect(title).to_contain_text("Lock after five tries")
    page.keyboard.press("j")
    expect(title).to_contain_text("Show the locked message")
    page.keyboard.press("k")
    expect(title).to_contain_text("Lock after five tries")
    page.keyboard.press("r")
    expect(page.locator("#left")).to_have_text("2 of 3 to review")
    page.keyboard.press("u")
    expect(page.locator("#left")).to_have_text("3 of 3 to review")
    title.locator(".edit").click()
    page.keyboard.type(" arjku")
    page.keyboard.press("Escape")
    expect(title).to_contain_text("Lock after five tries")
    assert all(c.status == Status.PENDING for c in site.store.cases())


def test_editing_in_place(page, site):
    site.with_cases()
    site.store.set_status("TC-001", Status.ACCEPTED)
    page.goto("/review")
    page.locator('[data-case="TC-001"]').click()
    page.locator('[data-edit="Title"]').focus()
    page.keyboard.press("Enter")
    page.get_by_role("textbox", name="Title").fill("Lock after exactly five tries")
    page.keyboard.press("Enter")
    expect(page.locator("#edited")).to_be_visible()
    expect(page.locator('[data-edit="Title"]')).to_be_focused()
    expect(page.locator("#left")).to_have_text("3 of 3 to review")
    page.locator('[data-edit="Expected result 2"]').click()
    page.get_by_role("textbox", name="Expected result 2").fill("The account is locked")
    page.locator(".tags").click()
    expect(page.locator('[data-edit="Expected result 2"]')).to_have_text("The account is locked")
    page.get_by_role("button", name="Add a step").click()
    page.get_by_role("textbox", name="Action").fill("Try to log in again")
    page.get_by_role("textbox", name="Expected behavior").fill("The locked message is displayed")
    page.keyboard.press("Enter")
    expect(page.locator(".steps tbody tr")).to_have_count(3)
    page.get_by_role("button", name="Remove step 1").click()
    expect(page.locator(".steps tbody tr")).to_have_count(2)
    page.locator("#edit-priority").select_option("low")
    eventually(lambda: site.store.case("TC-001").test_case.priority == "low")
    saved = site.store.case("TC-001").test_case
    assert saved.title == "Lock after exactly five tries"
    assert saved.steps == ["Submit the form", "Try to log in again"]
    page.locator('[data-edit="Title"]').click()
    page.get_by_role("textbox", name="Title").fill("")
    page.keyboard.press("Enter")
    toast(page, "can't be empty")


def test_moving_from_one_field_straight_into_another_keeps_both_edits(page, site):
    site.with_cases()
    page.goto("/review")
    page.locator('[data-edit="Title"]').click()
    page.get_by_role("textbox", name="Title").fill("The first change")
    page.locator('[data-edit="Step 1"]').click()
    page.get_by_role("textbox", name="Step 1").fill("The second change")
    page.keyboard.press("Enter")
    expect(page.locator('[data-edit="Step 1"]')).to_have_text("The second change")
    expect(page.locator('[data-edit="Title"]')).to_have_text("The first change")


def test_accepting_straight_after_typing_accepts_the_edited_version(page, site):
    site.with_cases()
    page.goto("/review")
    page.locator('[data-edit="Title"]').click()
    page.get_by_role("textbox", name="Title").fill("The version I want")
    page.locator("#accept").click(delay=120)
    expect(page.locator("#left")).to_have_text("2 of 3 to review")
    saved = site.store.case("TC-001")
    assert saved.status == Status.ACCEPTED and saved.test_case.title == "The version I want"


def test_a_refused_edit_keeps_what_was_typed(page, site):
    site.with_cases()
    page.goto("/review")
    page.locator('[data-edit="Title"]').click()
    box = page.get_by_role("textbox", name="Title")
    box.fill("abc")
    page.keyboard.press("Enter")
    toast(page, "at least")
    expect(box).to_have_value("abc")
    page.keyboard.press("Escape")
    expect(page.locator('[data-edit="Title"]')).to_have_text("Lock after five tries")


def test_text_from_a_model_is_never_run_as_code(page, site):
    attack = '<img src=x onerror="document.title=1"><script>document.title=2</script>'
    group = site.store.create_group(title=attack, source_ref="US-01", story_text=attack,
                                    criteria=[attack])
    site.store.add_cases(group, [make_case(attack, criterion=1, test_data={attack: attack}),
                                  make_case("Still waiting")])
    site.store.set_status("TC-001", Status.ACCEPTED)
    for path in ("/", "/review", "/review?view=coverage", "/library", "/export"):
        page.goto(path)
        expect(page.get_by_text("<img src=x").first).to_be_attached()
        assert page.locator("img[src=x]").count() == 0
        assert "Test Case Generator" in page.title()


def test_finishing_a_story_offers_the_next_step(page, site):
    site.with_cases()
    page.goto("/review")
    expect(page.locator("#left")).to_have_text("3 of 3 to review")
    for left in (2, 1):
        page.keyboard.press("a")
        expect(page.locator("#left")).to_have_text(f"{left} of 3 to review")
    page.keyboard.press("a")
    expect(page.get_by_role("dialog")).to_contain_text("You accepted 3 of 3")
    page.get_by_role("dialog").get_by_role("button", name="Export").click()
    expect(page.locator("#summary")).to_have_text("3 cases from 1 story")


def test_coverage_shows_gaps_and_fills_one(page, site):
    site.with_gemini()
    site.with_cases()
    site.provider.replies = [answer("A message for wrong input", criterion=1)]
    page.goto("/review?view=coverage")
    expect(page.get_by_role("button", name="TC-001, To review")).to_be_visible()
    page.get_by_role("button", name="Add one negative test for: It locks after 5 tries").click()
    page.get_by_role("button", name="Generate", exact=True).click()
    page.get_by_role("button", name="Send to Google").click()
    expect(page.get_by_role("button", name="TC-004, To review")).to_be_visible()
    page.get_by_role("button", name="TC-004, To review").click()
    expect(page.locator(".case-title")).to_contain_text("A message for wrong input")


def test_linking_a_case_to_a_requirement(page, site):
    site.with_cases()
    page.goto("/review")
    choice = page.get_by_role("button", name="Login resets the counter")
    choice.click()
    expect(choice).to_have_attribute("aria-pressed", "true")
    assert site.store.case("TC-001").test_case.criterion == 3


# Library, export and data


def test_deleting_warns_only_about_work_that_would_be_lost(page, site):
    site.with_cases()
    site.store.set_status("TC-001", Status.ACCEPTED)
    page.goto("/library")
    page.get_by_role("button", name="Delete Account lockout").click()
    expect(page.get_by_role("dialog")).to_contain_text("1 accepted case you haven't exported")
    page.get_by_role("button", name="Delete anyway").click()
    toast(page, "moved to Recently deleted")
    page.locator("#toasts").get_by_role("button", name="Undo").click()
    expect(page.locator("#stories")).to_contain_text("Account lockout")
    site.store.mark_exported(["TC-001"])
    page.reload()
    page.get_by_role("button", name="Delete Account lockout").click()
    toast(page, "moved to Recently deleted")
    page.get_by_role("link", name="Recently deleted").click()
    expect(page.locator("#deleted")).to_contain_text("30 days left")
    page.get_by_role("button", name="Restore Account lockout").click()
    page.get_by_role("link", name="Library", exact=True).click()
    expect(page.locator("#stories")).to_contain_text("Account lockout")


def test_search_and_rename(page, site):
    site.with_cases()
    page.goto("/library")
    page.get_by_label("Search stories and cases").fill("banana")
    expect(page.get_by_text("Nothing matches")).to_be_visible()
    page.get_by_label("Search stories and cases").fill("reset the counter")
    page.get_by_role("button", name="Rename Account lockout").click()
    page.get_by_role("dialog").get_by_label("Name").fill("Lockout rules")
    page.get_by_role("dialog").get_by_role("button", name="Rename").click()
    expect(page.locator("#stories")).to_contain_text("Lockout rules")


def test_export_downloads_only_accepted_cases(page, site):
    site.with_cases()
    site.store.set_status("TC-002", Status.ACCEPTED)
    page.goto("/export")
    expect(page.get_by_text("2 cases still to review")).to_be_visible()
    with page.expect_download() as waiting:
        page.locator("#download").click()
    assert waiting.value.suggested_filename.endswith(".csv")
    with open(waiting.value.path(), encoding="utf-8-sig", newline="") as file:
        assert {row["ID"] for row in csv.DictReader(file)} == {"TC-002"}
    toast(page, f"Download started: {waiting.value.suggested_filename}")
    expect(page.get_by_text("Exported today")).to_be_visible()


def test_backup_restore_and_delete_everything(page, site, tmp_path):
    site.with_cases()
    page.goto("/privacy")
    with page.expect_download() as waiting:
        page.get_by_role("button", name="Download a backup").click()
    backup = tmp_path / "backup.sqlite3"
    waiting.value.save_as(backup)
    page.get_by_role("button", name="Delete everything").click()
    question = page.get_by_role("dialog")
    expect(question).to_contain_text("1 story, 3 test cases")
    expect(question.locator("#erase-now")).to_be_disabled()
    question.get_by_role("textbox").fill("delete everything")
    question.locator("#erase-now").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Turn a user story into test cases")
    assert site.store.cases() == []
    page.goto("/privacy")
    page.locator("#restore").set_input_files(backup)
    page.get_by_role("dialog").get_by_role("button", name="Restore backup").click()
    toast(page, "Backup restored: 1 story")
    assert len(site.store.cases()) == 3


def test_analysis_numbers_and_table(page, site):
    site.with_cases()
    site.store.set_status("TC-001", Status.ACCEPTED)
    page.goto("/analysis")
    expect(page.locator("#total-created")).to_have_text("3")
    expect(page.locator("#total-accepted")).to_have_text("1")
    expect(page.locator(".bar").last).to_have_accessible_name(
        re.compile("1 accepted, 2 to review, 0 rejected"))
    page.get_by_role("button", name="Show table").click()
    expect(page.locator(".chart tbody tr")).to_have_count(8)
    page.get_by_role("button", name="All time").click()
    expect(page.locator("#total-created")).to_have_text("3")


# Everyone can use it


@pytest.mark.parametrize("filled", [False, True], ids=["empty", "with cases"])
@pytest.mark.parametrize("path", PAGES)
def test_every_page_is_accessible_and_fits_small_windows(page, site, path, filled):
    if filled:
        site.with_gemini()
        site.with_cases()
        site.store.set_status("TC-001", Status.ACCEPTED)
        site.store.delete_case("TC-003")
    for width in (1280, 1024, 375):
        page.set_viewport_size({"width": width, "height": 800})
        page.goto(path)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        found = Axe().run(page).response["violations"]
        assert [(v["id"], [n["html"][:120] for n in v["nodes"]]) for v in found] == []
        assert page.evaluate(
            "document.querySelector('main').scrollWidth <= document.querySelector('main').clientWidth"
        ), f"{path} scrolls sideways at {width}px"
        covered = page.evaluate("""() => [...document.querySelectorAll('main .btn')].filter((b) => {
            b.scrollIntoView({block: 'center'}); const r = b.getBoundingClientRect();
            const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            return !b.contains(top) && !b.closest('label'); }).map((b) => b.textContent)""")
        assert covered == [], f"Buttons are covered at {width}px"


def test_the_main_path_works_with_only_the_keyboard(page, site):
    site.with_cases()
    page.goto("/")
    expect(page.get_by_role("link", name="Start reviewing")).to_be_visible()
    page.keyboard.press("Tab")
    expect(page.get_by_text("Skip to content")).to_be_focused()
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Start reviewing")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_be_focused()
    for _ in range(40):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.id") == "accept":
            break
    page.keyboard.press("Enter")
    expect(page.locator("#left")).to_have_text("2 of 3 to review")
    expect(page.locator("#accept")).to_be_focused()


def test_skip_to_content_does_not_reload_the_page(page, site):
    site.with_cases()
    page.goto("/")
    page.locator("main h1").evaluate("(title) => { title.dataset.same = 'yes'; }")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    expect(page.locator("#main")).to_be_focused()
    expect(page.locator("main h1")).to_have_attribute("data-same", "yes")


def test_back_button_returns_to_the_page_before(page, site):
    site.with_cases()
    page.goto("/library")
    page.get_by_role("link", name="Account lockout", exact=True).click()
    expect(page.locator(".queue")).to_be_visible()
    page.go_back()
    expect(page.get_by_role("heading", level=1)).to_have_text("Library")


def test_messages_go_away_soon(page, site):
    site.with_cases()
    page.goto("/review")
    page.locator("#accept").click()
    toast(page, "TC-001 accepted.")
    page.mouse.move(5, 5)
    expect(page.locator(".toast")).to_have_count(0, timeout=4800)


def test_any_ollama_model_can_be_typed_in(page, site):
    page.goto("/models")
    page.get_by_label("Use another Ollama model").fill("hf.co/someone/my-model:Q4")
    page.get_by_role("button", name="Use this model").click()
    toast(page, "now uses hf.co/someone/my-model:Q4")
    assert "hf.co/someone/my-model:Q4" in site.env.read_text()


def test_home_shows_progress_and_untested_requirements(page, site):
    site.with_cases()
    site.store.set_status("TC-001", Status.ACCEPTED)
    site.store.set_status("TC-002", Status.REJECTED)
    page.goto("/")
    story = page.locator("#progress li")
    expect(story).to_contain_text("1 to review, 1 accepted, 1 rejected")
    story.get_by_role("link", name="1 requirement has no test").click()
    expect(page.locator("#view-coverage")).to_have_attribute("aria-pressed", "true")


def test_home_still_lists_stories_when_everything_is_reviewed(page, site):
    site.with_cases()
    for case in ("TC-001", "TC-002", "TC-003"):
        site.store.set_status(case, Status.ACCEPTED)
    page.goto("/")
    expect(page.locator("#progress li")).to_contain_text("3 accepted")
    page.get_by_role("link", name="Open Account lockout").click()
    expect(page.locator(".case-title")).to_be_visible()


def test_home_banner_is_readable_on_a_phone(page, site):
    site.with_cases()
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto("/")
    assert page.locator(".hero h1").bounding_box()["width"] > 200


# The project page in docs, which is published on its own

class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@pytest.fixture(scope="module")
def docs():
    folder = Path(__file__).parent.parent / "docs"
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(folder)))
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


@pytest.fixture(params=[1280, 390])
def project_page(browser, docs, request):
    context = browser.new_context(viewport={"width": request.param, "height": 800},
                                  reduced_motion="reduce")
    opened = context.new_page()
    missing = []
    opened.on("response", lambda got: got.ok or missing.append(got.url))
    opened.goto(docs, wait_until="load")
    yield opened
    assert missing == []
    context.close()


def test_project_page_has_no_barriers_and_fits(project_page):
    for picture in project_page.locator("img").all():
        picture.scroll_into_view_if_needed()
        expect(picture).not_to_have_js_property("naturalWidth", 0)
    for chosen in (None, "2"):
        if chosen:
            project_page.locator(f"[data-requirement='{chosen}']").click()
        results = Axe().run(project_page)
        assert results.violations_count == 0, results.generate_report()
    width = project_page.evaluate("document.documentElement.scrollWidth")
    assert width <= project_page.viewport_size["width"]


def test_project_page_shows_what_checks_a_requirement(project_page):
    button = project_page.locator("[data-requirement='3']")
    button.click()
    expect(project_page.locator("#found")).to_have_text("1 of 6 example cases checks this")
    expect(project_page.locator(".cards details:not(.out)")).to_contain_text("resets the counter")
    button.click()
    expect(project_page.locator(".cards details:not(.out)")).to_have_count(6)
