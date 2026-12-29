import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from types import SimpleNamespace as Obj

import anthropic
import httpx
import httpx2
import pytest
from google.genai import errors as google_errors

from testgen.generate import answer_schema
from testgen.providers import (
    ClaudeProvider, GeminiProvider, InvalidModelOutputError, OllamaProvider, ProviderError,
    Stopped, make_provider,
)
from testgen.settings import Settings

SCHEMA = answer_schema(api=False)


def failure(action) -> ProviderError:
    with pytest.raises(ProviderError) as caught:
        action()
    return caught.value


# Ollama, against a real local server


@pytest.fixture
def ollama():
    seen = []
    script = {"status": 200, "lines": [], "models": [{"name": "phi4-mini:latest", "size": 5},
                                                     {"name": "big-cloud", "size": 1}]}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(script["status"], json.dumps({"models": script["models"]}).encode())

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self._send(script["status"], b"".join(
                (line if isinstance(line, bytes) else json.dumps(line).encode()) + b"\n"
                for line in script["lines"]
            ))

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    yield Obj(url=f"http://127.0.0.1:{server.server_port}", seen=seen, script=script)
    server.shutdown()
    server.server_close()


def words(*parts):
    return [{"message": {"content": part}} for part in parts]


def test_ollama_streams_an_answer_and_is_held_to_the_format(ollama):
    ollama.script["lines"] = words('{"test_', 'cases": []}')
    provider = OllamaProvider(ollama.url, "phi4-mini")
    assert provider.generate("Hello", SCHEMA, Event()) == '{"test_cases": []}'
    assert ollama.seen[0]["format"] == SCHEMA
    assert ollama.seen[0]["messages"][1]["content"] == "Hello"


def test_ollama_can_be_stopped_mid_answer(ollama):
    ollama.script["lines"] = words("a", "b")
    stop = Event()
    stop.set()
    with pytest.raises(Stopped):
        OllamaProvider(ollama.url, "phi4-mini").generate("Hello", SCHEMA, stop)


def test_ollama_problems_are_explained(ollama):
    provider = OllamaProvider(ollama.url, "phi4-mini")
    ask = lambda: provider.generate("Hello", SCHEMA, Event())
    ollama.script["status"] = 404
    assert "ollama pull phi4-mini" in str(failure(ask))
    ollama.script["status"] = 500
    assert failure(ask).kind == "unavailable"
    ollama.script.update(status=200, lines=[{"error": "out of memory"}])
    assert "memory" in str(failure(ask))
    ollama.script["lines"] = [b"{broken"]
    assert failure(ask).kind == "unavailable"
    ollama.script["lines"] = []
    with pytest.raises(InvalidModelOutputError):
        ask()


def test_ollama_that_is_not_running():
    provider = OllamaProvider("http://127.0.0.1:9", "phi4-mini")
    for action in (provider.check, lambda: provider.generate("x", SCHEMA, Event())):
        assert failure(action).kind == "not_running"


def test_ollama_lists_models_and_marks_those_that_leave_the_computer(ollama):
    provider = OllamaProvider(ollama.url, "phi4-mini")
    provider.check()
    assert [(m["name"], m["cloud"]) for m in provider.models()] == [
        ("big-cloud", True), ("phi4-mini:latest", False),
    ]
    assert failure(OllamaProvider(ollama.url, "other").check).kind == "model_missing"


# Gemini


def gemini(reply):
    calls = []

    def stream(**request):
        calls.append(request)
        if isinstance(reply, Exception):
            raise reply
        yield from (Obj(text=text) for text in reply)

    client = Obj(models=Obj(generate_content_stream=stream))
    return GeminiProvider("", "gemini-x", client=client), calls


def google(code, message="problem"):
    return google_errors.APIError(code, {"error": {"code": code, "message": message}})


def test_gemini_answers_with_the_format_it_was_given():
    provider, calls = gemini(["{", None, "}"])
    assert provider.generate("Hello", SCHEMA, Event()) == "{}"
    assert calls[0]["config"].response_json_schema == SCHEMA


@pytest.mark.parametrize("error,kind", [
    (google(400, "API key not valid. Please pass a valid API key."), "bad_key"),
    (google(403), "bad_key"), (google(404), "model_missing"), (google(429), "rate_limit"),
    (google(503), "unavailable"), (google(400), "refused"),
    (httpx.ConnectError("x"), "unavailable"), (httpx.ReadTimeout("x"), "timeout"),
])
def test_gemini_problems_are_explained(error, kind):
    provider, _ = gemini(error)
    problem = failure(lambda: provider.generate("Hello", SCHEMA, Event()))
    assert problem.kind == kind and "Gemini" in str(problem)
    assert "http" not in str(problem) and "{" not in str(problem)


def test_gemini_stop_and_empty_answers():
    stop = Event()
    stop.set()
    with pytest.raises(Stopped):
        gemini(["a"])[0].generate("x", SCHEMA, stop)
    with pytest.raises(InvalidModelOutputError):
        gemini([])[0].generate("x", SCHEMA, Event())


# Claude


def claude(reply, model="claude-opus-5-6"):
    calls = []

    @contextmanager
    def stream(**request):
        calls.append(request)
        if isinstance(reply, Exception):
            raise reply
        class Running:
            def __iter__(self):
                return iter([1, 2])

            def get_final_message(self):
                return reply
        yield Running()

    client = Obj(beta=Obj(messages=Obj(stream=stream)))
    return ClaudeProvider("", model, client=client), calls


def message(text="{}", stop_reason="end_turn"):
    return Obj(stop_reason=stop_reason,
               content=[Obj(type="thinking"), Obj(type="text", text=text)])


def claude_error(kind, status, text="problem"):
    response = httpx2.Response(status, request=httpx2.Request("POST", "https://x.test"))
    return kind(text, response=response, body=None)


def test_claude_answers_with_the_format_it_was_given():
    provider, calls = claude(message('{"a": 1}'))
    assert provider.generate("Hello", SCHEMA, Event()) == '{"a": 1}'
    assert calls[0]["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert calls[0]["fallbacks"] == "default"
    provider, calls = claude(message(), "claude-haiku-5-5")
    provider.generate("Hello", SCHEMA, Event())
    assert "fallbacks" not in calls[0]


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_unfinished_claude_answers_are_not_used(reason):
    with pytest.raises(InvalidModelOutputError):
        claude(message(stop_reason=reason))[0].generate("x", SCHEMA, Event())


@pytest.mark.parametrize("error,kind", [
    (claude_error(anthropic.AuthenticationError, 401), "bad_key"),
    (claude_error(anthropic.NotFoundError, 404), "model_missing"),
    (claude_error(anthropic.RateLimitError, 429), "rate_limit"),
    (claude_error(anthropic.InternalServerError, 529), "unavailable"),
    (claude_error(anthropic.BadRequestError, 400, "Your credit balance is too low"), "billing"),
    (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x.test")), "unavailable"),
    (anthropic.APITimeoutError(request=httpx2.Request("POST", "https://x.test")), "timeout"),
])
def test_claude_problems_are_explained(error, kind):
    problem = failure(lambda: claude(error)[0].generate("x", SCHEMA, Event()))
    assert problem.kind == kind and "Claude" in str(problem)


def test_claude_can_be_stopped():
    stop = Event()
    stop.set()
    with pytest.raises(Stopped):
        claude(message())[0].generate("x", SCHEMA, stop)


def test_cloud_models_without_a_key_say_where_to_add_one(tmp_path):
    settings = Settings(tmp_path / ".env")
    for name in ("gemini", "claude"):
        problem = failure(lambda: make_provider(settings, name))
        assert problem.kind == "no_key" and "AI models page" in str(problem)
    assert make_provider(settings, "ollama").model == "phi4-mini"


def test_real_clients_can_be_built(tmp_path):
    settings = Settings(tmp_path / ".env")
    for name in ("gemini", "claude"):
        settings.save_key(name, "not-a-real-key-123")
        assert make_provider(settings, name).model == settings.model(name)


def test_gemini_does_not_print_warnings_in_the_terminal(caplog, monkeypatch):
    from google import genai
    from google.genai.models import Models

    monkeypatch.setattr(Models, "_logged_afc_warning", False)
    monkeypatch.setattr(Models, "_generate_content_stream", lambda *_, **__: iter([Obj(text="{}")]))
    provider = GeminiProvider("test-key", "gemini-test", client=genai.Client(api_key="test-key"))
    assert provider.generate("Hello", {"type": "object"}, Event()) == "{}"
    assert caplog.messages == []
