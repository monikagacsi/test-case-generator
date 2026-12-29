"""Which AI to use, and its key. Kept in the .env file on this computer."""

import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values, set_key, unset_key

PROVIDERS = ("ollama", "gemini", "claude")
KEY_NAMES = {"gemini": "LLM_API_KEY", "claude": "ANTHROPIC_API_KEY"}
MODEL_NAMES = {"ollama": "OLLAMA_MODEL", "gemini": "LLM_MODEL", "claude": "ANTHROPIC_MODEL"}
DEFAULT_MODELS = {
    "ollama": "phi4-mini",
    "gemini": "gemini-3.8-flash",
    "claude": "claude-opus-5-6",
}
MODEL_CHOICES = {
    "gemini": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
    "claude": ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"],
}
# Only ideas to pick from. Any other name Ollama knows can be typed in.
OLLAMA_SUGGESTIONS = [
    "phi4-mini", "phi4", "llama3.2", "llama3.1", "gemma4", "gemma3", "qwen3.5", "qwen3",
    "mistral", "mistral-nemo", "mistral-small", "gpt-oss", "deepseek-r1",
]
DEFAULT_OLLAMA_URL = "http://localhost:11434"
PLACEHOLDER_KEYS = {"your-key-here", "your-gemini-api-key"}


class Settings:
    def __init__(self, path: str | Path = ".env") -> None:
        self.path = Path(path)
        self._protect()

    def _get(self, name: str) -> str:
        return (dotenv_values(self.path).get(name) or "").strip() if self.path.exists() else ""

    def _set(self, name: str, value: str) -> None:
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        set_key(self.path, name, value)
        self._protect()

    def _protect(self) -> None:
        """Only this computer's user may read the file that holds the keys."""
        if self.path.exists():
            self.path.chmod(stat.S_IRUSR | stat.S_IWUSR)

    @property
    def provider(self) -> str:
        """The chosen default, or an empty string before anything is set up."""
        chosen = self._get("LLM_PROVIDER").lower()
        if chosen in PROVIDERS:
            return chosen
        return "gemini" if self.key("gemini") else ""

    def choose(self, provider: str, model: str) -> None:
        self._check(provider)
        model = model.strip()
        if not re.fullmatch(r"[\w.:/@-]{1,120}", model, re.ASCII):
            raise ValueError("That model name isn't valid.")
        self._set("LLM_PROVIDER", provider)
        self._set(MODEL_NAMES[provider], model)

    def model(self, provider: str) -> str:
        self._check(provider)
        return self._get(MODEL_NAMES[provider]) or DEFAULT_MODELS[provider]

    def key(self, provider: str) -> str:
        value = self._get(KEY_NAMES[provider]) if provider in KEY_NAMES else ""
        return "" if value in PLACEHOLDER_KEYS else value

    def save_key(self, provider: str, key: str) -> None:
        if provider not in KEY_NAMES:
            raise ValueError("This model doesn't use a key.")
        key = key.strip()
        if not re.fullmatch(r"[\x21-\x7e]{8,400}", key) or "'" in key:
            raise ValueError("That doesn't look like an API key. Copy it again, without spaces.")
        self._set(KEY_NAMES[provider], key)

    def remove_key(self, provider: str) -> None:
        if provider not in KEY_NAMES:
            raise ValueError("This model doesn't use a key.")
        if self._get(KEY_NAMES[provider]):
            unset_key(self.path, KEY_NAMES[provider])

    @property
    def ollama_url(self) -> str:
        return (self._get("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_URL).rstrip("/")

    def destination(self, provider: str, model: str) -> str:
        """Who receives the story. An empty string means it stays on this computer."""
        self._check(provider)
        if provider == "gemini":
            return "Google"
        if provider == "claude":
            return "Anthropic"
        host = urlsplit(self.ollama_url).hostname or ""
        if host not in ("localhost", "127.0.0.1", "::1"):
            return host
        return "Ollama's cloud" if is_ollama_cloud(model) else ""

    @staticmethod
    def _check(provider: str) -> None:
        if provider not in PROVIDERS:
            raise ValueError("Choose a local model, Gemini or Claude.")


def is_ollama_cloud(model: str) -> bool:
    """Ollama lists some models that really run on its own servers."""
    return model.endswith(("-cloud", ":cloud"))
