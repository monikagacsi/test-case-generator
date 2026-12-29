"""The web server. It answers only this computer, and only this app's own page."""

import json
import secrets
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Callable, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from testgen.analysis import analyse
from testgen.exports import EXPORTERS, accepted
from testgen.generate import (
    CASES_PER_OPERATION, DEFAULT_CASES, MAX_CASES, STORY_CATEGORIES, Job, plan_gap,
    plan_openapi, plan_stories,
)
from testgen.ingest import parse_stories, story_from_text
from testgen.openapi import parse_openapi_document
from testgen.providers import OllamaProvider, Provider, ProviderError, make_provider
from testgen.schema import Category, ReviewItem, Status, StoryGroup, TestCase
from testgen.settings import MODEL_CHOICES, OLLAMA_SUGGESTIONS, PROVIDERS, Settings
from testgen.storage import TRASH_DAYS, Store

WEB = Path(__file__).parent / "web"
LOCAL_NAMES = {"127.0.0.1", "localhost", "[::1]"}
MAX_REQUEST_BYTES = 3_000_000
MAX_BACKUP_BYTES = 200_000_000
MAX_STORIES_PER_RUN = 50
ERASE_PHRASE = "delete everything"
PAGES = ("", "generate", "review", "library", "export", "analysis", "models", "privacy")
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class Refused(Exception):
    def __init__(self, status: int, message: str, **extra: Any) -> None:
        self.status, self.body = status, {"error": message, **extra}


# What the page may send

class Input(BaseModel):
    kind: Literal["text", "markdown", "openapi"]
    content: str = Field(max_length=MAX_REQUEST_BYTES)
    title: str = Field(default="", max_length=200)
    filename: str = Field(default="", max_length=255)


class ModelChoice(BaseModel):
    provider: str = ""
    model: str = Field(default="", max_length=120)
    consent: bool = False


class GenerateRequest(Input, ModelChoice):
    selected: list[str] = Field(default=[], max_length=1000)
    types: list[Category] = list(STORY_CATEGORIES)
    count: int = Field(default=DEFAULT_CASES, ge=1, le=MAX_CASES)


class GapRequest(ModelChoice):
    type: Category
    criterion: int | None = None


class StatusChange(BaseModel):
    status: Status


class CriterionChange(BaseModel):
    criterion: int | None


class Title(BaseModel):
    title: str = Field(max_length=1000)


class StepEdit(BaseModel):
    action: str = Field(max_length=4000)
    expected: str = Field(max_length=4000)


class DataEdit(BaseModel):
    name: str = Field(max_length=400)
    value: str = Field(max_length=8000)


class CaseEdit(BaseModel):
    title: str = Field(max_length=500)
    type: Category
    priority: Literal["high", "medium", "low"]
    preconditions: list[str] = Field(max_length=100)
    steps: list[StepEdit] = Field(max_length=100)
    test_data: list[DataEdit] = Field(max_length=200)


class TrashItem(BaseModel):
    kind: Literal["story", "case"]
    id: str


class ExportRequest(BaseModel):
    group_ids: list[str] = Field(max_length=5000)
    format: Literal["csv", "csv-steps", "md", "json"]


class Key(BaseModel):
    key: str = Field(max_length=1000)


class Confirm(BaseModel):
    confirm: str = Field(max_length=100)


# What the page receives

_NOTES = {
    "Low value: title is too generic": "The title doesn't say what this proves.",
    "Low value: expected result is vague": "An expected result is vague. Say what you should see.",
    "Low value: no meaningful steps": "The steps don't say what to do.",
    "Low value: boundary test has no concrete test data": "Add the exact values to test at the limit.",
}


def _display(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _notes(item: ReviewItem) -> list[dict]:
    notes = []
    for flag in item.flags:
        if flag.startswith("Possible duplicate of "):
            other = flag.removeprefix("Possible duplicate of ").split(" ")[0]
            notes.append({"text": f"Very similar to {other}.", "case": other})
        else:
            notes.append({"text": _NOTES.get(flag, flag), "case": None})
    return notes


def case_view(item: ReviewItem) -> dict:
    case = item.test_case
    return {
        "id": item.id,
        "group_id": item.group_id,
        "status": item.status.value,
        "edited": item.manually_edited,
        "title": case.title,
        "type": case.category.value,
        "priority": case.priority.value,
        "preconditions": case.preconditions,
        "steps": [
            {"action": action, "expected": expected}
            for action, expected in zip(case.steps, case.expected_results)
        ],
        "test_data": [
            {"name": name, "value": _display(value)}
            for name, value in (case.test_data or {}).items()
        ],
        "api": case.api.model_dump(mode="json") if case.api else None,
        "criterion": case.criterion,
        "notes": _notes(item),
        "exported": item.exported_at is not None,
    }


def group_view(group: StoryGroup) -> dict:
    return group.model_dump(mode="json", exclude={"story_text", "source_ref"})


def untested(group: StoryGroup, items: list[ReviewItem]) -> int:
    """Requirements without a usable test. Unknown, so 0, if no case was ever linked to one."""
    linked = [i for i in items if i.test_case.criterion]
    covered = {i.test_case.criterion for i in linked if i.status != Status.REJECTED}
    return len(set(range(1, len(group.criteria) + 1)) - covered) if linked else 0


def _edited_case(current: ReviewItem, edit: CaseEdit) -> TestCase:
    """Check an edit and explain any problem in words the page can show."""
    before = current.test_case
    title = " ".join(edit.title.split())
    if len(title) < 5:
        raise ValueError("Give the test a title of at least 5 characters.")
    if not edit.steps:
        raise ValueError("A test needs at least one step.")
    for number, step in enumerate(edit.steps, start=1):
        if not step.action.strip():
            raise ValueError(f"Step {number} is empty. Describe it or remove it.")
        if len(step.expected.strip()) < 5:
            raise ValueError(f"Say what should happen after step {number}.")
    names = [data.name.strip() for data in edit.test_data]
    if "" in names:
        raise ValueError("Give every piece of test data a name.")
    if len(set(names)) != len(names):
        raise ValueError("Two pieces of test data have the same name.")
    original = before.test_data or {}
    # Untouched values keep their type, so a number stays a number in exports.
    data = {
        name: original[name] if name in original and _display(original[name]) == d.value
        else d.value
        for name, d in zip(names, edit.test_data)
    }
    return TestCase(
        title=title,
        category=edit.type,
        priority=edit.priority,
        source_ref=before.source_ref,
        preconditions=[text.strip() for text in edit.preconditions if text.strip()],
        steps=[step.action.strip() for step in edit.steps],
        expected_results=[step.expected.strip() for step in edit.steps],
        test_data=data or None,
        api=before.api,
        criterion=before.criterion,
    )


def _read_input(request: Input):
    """Return the stories, or the API document, found in what the user gave."""
    if not request.content.strip():
        raise ValueError("Add a story first." if request.kind == "text" else "That file is empty.")
    if request.kind == "openapi":
        return parse_openapi_document(request.content)
    if request.kind == "text":
        return [story_from_text(request.title, request.content)]
    stories = parse_stories(request.content)
    if not stories:
        raise ValueError("No user stories were found in that file.")
    return stories


def create_app(
    database: str | Path,
    env_file: str | Path,
    *,
    provider_factory: Callable[[Settings, str, str], Provider] = make_provider,
) -> FastAPI:
    store = Store(database)
    store.erase_expired()
    settings = Settings(env_file)
    token = secrets.token_urlsafe(32)
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.state.store, app.state.settings, app.state.token = store, settings, token
    app.state.job = None
    job_lock = Lock()

    # Protections

    @app.middleware("http")
    async def protect(request: Request, call_next):
        refusal = _refusal(request)
        response = refusal or await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    def _refusal(request: Request) -> Response | None:
        def no(status: int, message: str) -> Response:
            return JSONResponse({"error": message}, status_code=status)

        host = request.headers.get("host", "")
        if host.rsplit(":", 1)[0] not in LOCAL_NAMES and host not in LOCAL_NAMES:
            return no(403, "This app only answers on this computer.")
        origin = request.headers.get("origin")
        if origin is not None and origin != f"http://{host}":
            return no(403, "Requests from other websites are refused.")
        if not request.url.path.startswith("/api/"):
            return None
        given = request.headers.get("x-session-token", "")
        if not secrets.compare_digest(given.encode(), token.encode()):
            return no(401, "The app was restarted. Reload this page to continue.")
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            limit = MAX_BACKUP_BYTES if request.url.path == "/api/restore" else MAX_REQUEST_BYTES
            length = request.headers.get("content-length", "0")
            if "transfer-encoding" in request.headers or not length.isdigit():
                return no(411, "This request has no size.")
            if int(length) > limit:
                return no(413, "That file is too large.")
        return None

    @app.exception_handler(Refused)
    async def _refused(_, error: Refused):
        return JSONResponse(error.body, status_code=error.status)

    @app.exception_handler(KeyError)
    async def _missing(_, error: KeyError):
        return JSONResponse(
            {"error": "That item no longer exists. It may have been deleted."}, status_code=404
        )

    @app.exception_handler(ValueError)
    async def _invalid(_, error: ValueError):
        message = "Something in that test case isn't valid." if isinstance(
            error, ValidationError
        ) else str(error)
        return JSONResponse({"error": message}, status_code=400)

    @app.exception_handler(ProviderError)
    async def _provider(_, error: ProviderError):
        return JSONResponse({"error": str(error), "kind": error.kind}, status_code=502)

    @app.exception_handler(RequestValidationError)
    async def _malformed(_, error: RequestValidationError):
        # The default answer repeats what was sent, which could include an API key.
        return JSONResponse({"error": "Something in that request isn't valid."}, status_code=422)

    # Pages

    def page() -> HTMLResponse:
        html = (WEB / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("{{token}}", token))

    for name in PAGES:
        app.add_api_route(f"/{name}", page, methods=["GET"])
    app.add_api_route("/review/{group_id}", lambda group_id: page(), methods=["GET"])
    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    # Home, library and review

    @app.get("/api/home")
    def home():
        groups = store.groups()
        recent = sorted(groups, key=lambda group: not group.pending_count)[:5]
        return {
            "waiting": sum(group.pending_count for group in groups),
            "waiting_stories": sum(group.pending_count > 0 for group in groups),
            "recent": [
                {**group_view(g), "untested": untested(g, store.cases(g.id))} for g in recent
            ],
            "ready_to_export": sum(group.unexported_count for group in groups),
            "stories": len(groups),
            "last_backup_at": store.get_meta("last_backup_at"),
            "provider": settings.provider,
            "job": app.state.job.as_dict() if app.state.job else None,
        }

    @app.get("/api/groups")
    def groups(q: str = ""):
        found = store.groups()
        words = q.casefold().split()
        if words:
            texts = {g.id: f"{g.title} {g.origin} {g.story_text}" for g in found}
            for item in store.cases():
                case = item.test_case
                texts[item.group_id] += " ".join(
                    ["", item.id, case.title, *case.steps, *case.expected_results]
                )
            found = [g for g in found if all(w in texts[g.id].casefold() for w in words)]
        return {"groups": [group_view(group) for group in found]}

    @app.get("/api/groups/{group_id}")
    def group(group_id: str):
        found = store.group(group_id)
        return {
            "group": {**group_view(found), "story_text": found.story_text},
            "cases": [case_view(item) for item in store.cases(group_id)],
        }

    @app.patch("/api/groups/{group_id}")
    def rename(group_id: str, change: Title):
        store.rename_group(group_id, change.title)
        return {"group": group_view(store.group(group_id))}

    @app.delete("/api/groups/{group_id}")
    def delete_group(group_id: str):
        store.delete_group(group_id)
        return {}

    @app.post("/api/cases/{item_id}/status")
    def set_status(item_id: str, change: StatusChange):
        return case_view(store.set_status(item_id, change.status))

    @app.put("/api/cases/{item_id}")
    def edit(item_id: str, change: CaseEdit):
        return case_view(store.edit_case(item_id, _edited_case(store.case(item_id), change)))

    @app.post("/api/cases/{item_id}/criterion")
    def set_criterion(item_id: str, change: CriterionChange):
        return case_view(store.set_criterion(item_id, change.criterion))

    @app.post("/api/cases/{item_id}/undo")
    def undo(item_id: str):
        return case_view(store.undo(item_id))

    @app.delete("/api/cases/{item_id}")
    def delete_case(item_id: str):
        store.delete_case(item_id)
        return {}

    @app.get("/api/trash")
    def trash():
        store.erase_expired()
        items = [
            {"kind": "story", "id": g.id, "title": g.title, "detail": "1 case" if g.case_count == 1 else f"{g.case_count} cases",
             "deleted_at": g.deleted_at}
            for g in store.groups(deleted=True)
        ] + [
            {"kind": "case", "id": item.id, "title": item.test_case.title,
             "detail": f"{item.id} in {title}", "deleted_at": deleted_at}
            for item, title, deleted_at in store.deleted_cases()
        ]
        return {
            "items": sorted(items, key=lambda i: i["deleted_at"], reverse=True),
            "days": TRASH_DAYS,
        }

    @app.post("/api/trash/restore")
    def restore_item(item: TrashItem):
        (store.restore_group if item.kind == "story" else store.restore_case)(item.id)
        return {}

    @app.post("/api/trash/erase")
    def erase_item(item: TrashItem):
        (store.erase_group if item.kind == "story" else store.erase_case)(item.id)
        return {}

    # Generating

    def _choose(choice: ModelChoice) -> tuple[str, str, Provider]:
        name = choice.provider or settings.provider
        if not name:
            raise Refused(409, "Choose an AI model first.", kind="no_model")
        model = choice.model or settings.model(name)
        receiver = settings.destination(name, model)
        if receiver:
            agreed = f"consent:{receiver}"
            if not choice.consent and not store.get_meta(agreed):
                raise Refused(
                    428, f"Your story will be sent to {receiver}.",
                    kind="consent", receiver=receiver, provider=name,
                )
            store.set_meta(agreed, "yes")
        return name, model, provider_factory(settings, name, model)

    def _start(job: Job, provider: Provider) -> dict:
        with job_lock:
            current = app.state.job
            if current and current.state in ("running", "stopping") and current is not job:
                raise Refused(409, "Test cases are already being generated. Wait or stop it first.")
            app.state.job = job
            Thread(target=job.run, args=(provider, store), daemon=True).start()
        return job.as_dict()

    @app.post("/api/inspect")
    def inspect(request: Input):
        """Show what was found in the input. Nothing is sent to an AI."""
        found = _read_input(request)
        if request.kind == "openapi":
            return {
                "title": found.title,
                "items": [
                    {"id": o.source_ref, "title": f"{o.method} {o.path}", "detail": o.summary}
                    for o in found.operations
                ],
                "skipped": found.skipped,
            }
        return {
            "title": found[0].title,
            "items": [
                {"id": s.id, "title": s.title, "detail": s.domain, "criteria": s.criteria}
                for s in found
            ],
            "skipped": [],
        }

    @app.post("/api/generate")
    def generate(request: GenerateRequest):
        found = _read_input(request)
        wanted = set(request.selected)
        if request.kind == "openapi":
            if wanted:
                found.operations = [o for o in found.operations if o.source_ref in wanted]
            if not found.operations:
                raise ValueError("Choose at least one endpoint.")
            sources, units = plan_openapi(found, CASES_PER_OPERATION, request.filename)
        else:
            if wanted and request.kind == "markdown":
                found = [story for story in found if story.id in wanted]
            if not found:
                raise ValueError("Choose at least one story.")
            if len(found) > MAX_STORIES_PER_RUN:
                raise ValueError(f"Choose up to {MAX_STORIES_PER_RUN} stories at a time.")
            types = [t for t in STORY_CATEGORIES if t in request.types]
            if not types:
                raise ValueError("Choose at least one type of test.")
            sources, units = plan_stories(
                found, types, request.count, request.filename or "Pasted"
            )
        _, _, provider = _choose(request)
        return _start(Job(sources, units), provider)

    @app.post("/api/groups/{group_id}/generate")
    def fill_gap(group_id: str, request: GapRequest):
        if request.type not in STORY_CATEGORIES:
            raise ValueError("Choose a type of test that fits a story.")
        sources, units = plan_gap(store, group_id, request.type, request.criterion)
        _, _, provider = _choose(request)
        return _start(Job(sources, units), provider)

    @app.get("/api/job")
    def job():
        return {"job": app.state.job.as_dict() if app.state.job else None}

    @app.post("/api/job/stop")
    def stop():
        if app.state.job:
            app.state.job.request_stop()
        return job()

    @app.post("/api/job/continue")
    def carry_on(choice: ModelChoice):
        """Ask again for the unfinished parts, with the same model or another one."""
        current = app.state.job
        if not current or current.state in ("running", "stopping"):
            raise Refused(409, "There is nothing to continue right now.")
        _, _, provider = _choose(choice)
        with job_lock:
            if current.state in ("running", "stopping"):
                raise Refused(409, "There is nothing to continue right now.")
            current.resume()
        return _start(current, provider)

    # Export and analysis

    @app.post("/api/export")
    def export(request: ExportRequest):
        chosen = set(request.group_ids)
        selection = [(g, store.cases(g.id)) for g in reversed(store.groups()) if g.id in chosen]
        ids = [item.id for _, items in selection for item in accepted(items)]
        if not ids:
            raise ValueError("Those stories have no accepted test cases yet.")
        build, media_type = EXPORTERS[request.format]
        content = build(selection)
        store.mark_exported(ids)
        return Response(content.encode("utf-8"), media_type=media_type)

    @app.get("/api/analysis")
    def analysis(range: str = "8w"):
        return analyse(store.cases(), range)

    # AI models

    def _model_view(name: str) -> dict:
        model = settings.model(name)
        view = {
            "id": name,
            "model": model,
            "choices": list(dict.fromkeys([*MODEL_CHOICES.get(name, []), model])),
            "has_key": bool(settings.key(name)),
            "receiver": settings.destination(name, model),
            "problem": None,
        }
        if name == "ollama":
            view["suggestions"] = OLLAMA_SUGGESTIONS
            local = OllamaProvider(settings.ollama_url, model)
            try:
                found = local.models()
                view["choices"] = [m["name"] for m in found]
                view["installed"] = found
                local.check()
            except ProviderError as error:
                view["problem"] = {"kind": error.kind, "message": str(error)}
        elif not view["has_key"]:
            view["problem"] = {"kind": "no_key", "message": "No API key added yet."}
        return view

    @app.get("/api/models")
    def models():
        return {"default": settings.provider, "providers": [_model_view(n) for n in PROVIDERS]}

    @app.post("/api/models/choose")
    def choose(choice: ModelChoice):
        settings.choose(choice.provider, choice.model or settings.model(choice.provider))
        return models()

    @app.post("/api/models/{provider}/key")
    def save_key(provider: str, change: Key):
        settings.save_key(provider, change.key)
        return models()

    @app.delete("/api/models/{provider}/key")
    def remove_key(provider: str):
        settings.remove_key(provider)
        return models()

    @app.post("/api/models/{provider}/test")
    def test(provider: str):
        """Check the connection without sending a story or using any paid tokens."""
        provider_factory(settings, provider, settings.model(provider)).check()
        return {"ok": True}

    # Data and privacy

    @app.get("/api/data")
    def data():
        live, removed = store.groups(), store.groups(deleted=True)
        cases = sum(g.case_count for g in [*live, *removed]) + len(store.deleted_cases())
        folder = store.backup_folder
        return {
            "stories": len(live) + len(removed),
            "cases": cases,
            "automatic_backups": len(list(folder.glob("*.sqlite3"))) if folder.exists() else 0,
            "location": str(store.path.resolve()),
            "last_backup_at": store.get_meta("last_backup_at"),
            "phrase": ERASE_PHRASE,
        }

    def _not_while_generating() -> None:
        if app.state.job and app.state.job.state in ("running", "stopping"):
            raise Refused(409, "Test cases are being generated. Wait or stop it first.")

    @app.post("/api/backup")
    def backup():
        return Response(store.backup(), media_type="application/octet-stream")

    @app.post("/api/restore")
    async def restore(request: Request):
        _not_while_generating()
        store.restore_backup(await request.body())
        app.state.job = None
        return {"stories": len(store.groups())}

    @app.post("/api/erase-everything")
    def erase_everything(request: Confirm):
        if request.confirm.strip().casefold() != ERASE_PHRASE:
            raise ValueError(f"Type “{ERASE_PHRASE}” to confirm.")
        _not_while_generating()
        store.erase_everything()
        app.state.job = None
        return {}

    return app
