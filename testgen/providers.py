"""The only code that talks to an AI model. Every provider behaves the same way."""

import json
from threading import Event
from typing import Protocol

import httpx
import requests

from testgen.prompts import SYSTEM_PROMPT
from testgen.settings import Settings, is_ollama_cloud

OLLAMA_CONNECT_SECONDS = 5
OLLAMA_SILENCE_SECONDS = 300
CLOUD_TIMEOUT_SECONDS = 60  # without a word from the model
CLOUD_LIMIT_SECONDS = 150  # for one whole answer
MAX_OUTPUT_TOKENS = 16_000


class Stopped(Exception):
    """The user pressed Stop."""


class InvalidModelOutputError(ValueError):
    """The model answered, but not with usable test cases."""


class ProviderError(RuntimeError):
    """The provider itself failed, so asking again right away is pointless."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        super().__init__(message)


class Provider(Protocol):
    name: str
    model: str
    pause_seconds: float
    limit_seconds: float | None

    def generate(self, prompt: str, schema: dict, stop: Event) -> str: ...

    def check(self) -> None:
        """Raise ProviderError if this provider can't be used. Costs nothing."""


def _status_error(name: str, code: int | None, model: str) -> ProviderError:
    if code in (401, 403):
        return ProviderError(
            "bad_key", f"{name} didn't accept your API key. Check it on the AI models page."
        )
    if code == 404:
        return ProviderError(
            "model_missing",
            f"{name} doesn't offer the model {model} to your account. "
            "Choose another one on the AI models page.",
        )
    if code == 429:
        return ProviderError(
            "rate_limit",
            f"{name} says you've reached its usage limit for now. "
            "Wait a while, or continue with another model.",
        )
    if code == 402:
        return ProviderError("billing", f"Your {name} account has no credit left.")
    if code is not None and code >= 500:
        return ProviderError(
            "unavailable",
            f"{name} is too busy or has a problem right now. "
            "Try again in a few minutes, or continue with another model.",
        )
    return ProviderError("refused", f"{name} couldn't process this request (error {code}).")


class OllamaProvider:
    name = "Ollama"
    pause_seconds = 0.0
    limit_seconds = None  # a small computer may need a long time

    def __init__(self, url: str, model: str) -> None:
        self.url = url
        self.model = model

    def _not_running(self) -> ProviderError:
        return ProviderError(
            "not_running", "Ollama isn't running. Open the Ollama app, then try again."
        )

    def _missing(self) -> ProviderError:
        return ProviderError(
            "model_missing",
            f"The model {self.model} isn't downloaded. In a terminal, run: ollama pull {self.model}",
        )

    def models(self) -> list[dict]:
        """List downloaded models, smallest first."""
        try:
            response = requests.get(
                f"{self.url}/api/tags", timeout=OLLAMA_CONNECT_SECONDS, allow_redirects=False
            )
            response.raise_for_status()
            found = response.json().get("models", [])
        except (requests.RequestException, ValueError, AttributeError) as error:
            raise self._not_running() from error
        return sorted(
            (
                {
                    "name": entry["name"],
                    "size": entry.get("size", 0),
                    "cloud": is_ollama_cloud(entry["name"]) or bool(entry.get("remote_host")),
                }
                for entry in found
                if entry.get("name")
            ),
            key=lambda entry: entry["size"],
        )

    def check(self) -> None:
        names = {entry["name"] for entry in self.models()}
        if self.model not in names and f"{self.model}:latest" not in names:
            raise self._missing()

    def generate(self, prompt: str, schema: dict, stop: Event) -> str:
        parts: list[str] = []
        try:
            with requests.post(
                f"{self.url}/api/chat",
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    "format": schema,
                    "stream": True,
                    "options": {"temperature": 0.4, "num_ctx": 8192},
                },
                stream=True,
                allow_redirects=False,
                timeout=(OLLAMA_CONNECT_SECONDS, OLLAMA_SILENCE_SECONDS),
            ) as response:
                if response.status_code == 404:
                    raise self._missing()
                if response.status_code != 200:
                    raise _status_error(self.name, response.status_code, self.model)
                for line in response.iter_lines():
                    if stop.is_set():
                        raise Stopped
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise ProviderError("unavailable", "Ollama stopped with an error. "
                                            "The model may need more memory than is free.")
                    parts.append(chunk.get("message", {}).get("content") or "")
        except requests.Timeout as error:
            raise ProviderError(
                "timeout", "The local model took too long to answer. Try a smaller model."
            ) from error
        except requests.ConnectionError as error:
            raise self._not_running() from error
        except (requests.RequestException, json.JSONDecodeError) as error:
            raise ProviderError("unavailable", "Ollama's answer was cut off. Try again.") from error
        return _text_or_error("".join(parts))


class GeminiProvider:
    name = "Gemini"
    pause_seconds = 4.0  # stay under the free tier's requests per minute
    limit_seconds = CLOUD_LIMIT_SECONDS

    def __init__(self, key: str, model: str, client=None) -> None:
        self.model = model
        if not key and client is None:
            raise ProviderError("no_key", "Add your Gemini API key on the AI models page first.")
        if client is None:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=key,
                http_options=types.HttpOptions(
                    timeout=CLOUD_TIMEOUT_SECONDS * 1000,
                ),
            )
        self._client = client

    def _call(self, action):
        from google.genai.errors import APIError

        try:
            return action()
        except APIError as error:
            # Google reports a wrong key as a plain "bad request".
            wrong_key = error.code == 400 and "api key" in str(error).lower()
            code = 401 if wrong_key else error.code
            raise _status_error(self.name, code, self.model) from error
        except httpx.TimeoutException as error:
            raise ProviderError("timeout", "Gemini took too long to answer. Try again.") from error
        except httpx.HTTPError as error:
            raise ProviderError(
                "unavailable", "Gemini couldn't be reached. Check your internet connection."
            ) from error

    def check(self) -> None:
        self._call(lambda: self._client.models.get(model=self.model))

    def generate(self, prompt: str, schema: dict, stop: Event) -> str:
        from google.genai import types

        def ask() -> str:
            parts: list[str] = []
            for chunk in self._client.models.generate_content_stream(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_json_schema=schema,
                    temperature=0.4,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    # Never used here, and Google prints a confusing warning while it is on.
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            ):
                if stop.is_set():
                    raise Stopped
                parts.append(chunk.text or "")
            return "".join(parts)

        return _text_or_error(self._call(ask))


class ClaudeProvider:
    name = "Claude"
    pause_seconds = 0.0
    limit_seconds = CLOUD_LIMIT_SECONDS

    def __init__(self, key: str, model: str, client=None) -> None:
        self.model = model
        if not key and client is None:
            raise ProviderError("no_key", "Add your Claude API key on the AI models page first.")
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=key, timeout=CLOUD_TIMEOUT_SECONDS, max_retries=0)
        self._client = client

    def _call(self, action):
        import anthropic

        try:
            return action()
        except anthropic.APITimeoutError as error:
            raise ProviderError("timeout", "Claude took too long to answer. Try again.") from error
        except anthropic.APIStatusError as error:
            no_credit = "credit balance" in str(error).lower()
            code = 402 if no_credit else error.status_code
            raise _status_error(self.name, code, self.model) from error
        except anthropic.APIConnectionError as error:
            raise ProviderError(
                "unavailable", "Claude couldn't be reached. Check your internet connection."
            ) from error

    def check(self) -> None:
        self._call(lambda: self._client.models.retrieve(self.model))

    def generate(self, prompt: str, schema: dict, stop: Event) -> str:
        request = {
            "model": self.model,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {
                "effort": "medium",
                "format": {"type": "json_schema", "schema": schema},
            },
        }
        if "haiku" not in self.model:
            # Another Claude model answers if a safety check declines a harmless security test.
            request |= {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

        def ask():
            with self._client.beta.messages.stream(**request) as stream:
                for _ in stream:
                    if stop.is_set():
                        raise Stopped
                return stream.get_final_message()

        message = self._call(ask)
        if message.stop_reason == "refusal":
            raise InvalidModelOutputError("Claude declined to write tests for this part.")
        if message.stop_reason != "end_turn":
            raise InvalidModelOutputError("Claude's answer was incomplete.")
        texts = [block.text for block in message.content if block.type == "text"]
        return _text_or_error(texts[-1] if texts else "")


def _text_or_error(text: str) -> str:
    if not text.strip():
        raise InvalidModelOutputError("The model returned an empty answer.")
    return text


def make_provider(settings: Settings, provider: str, model: str = "") -> Provider:
    model = model or settings.model(provider)
    if provider == "ollama":
        return OllamaProvider(settings.ollama_url, model)
    if provider == "gemini":
        return GeminiProvider(settings.key("gemini"), model)
    return ClaudeProvider(settings.key("claude"), model)
