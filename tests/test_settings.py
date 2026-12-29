from pathlib import Path
import stat

import pytest

from testgen.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / ".env")


def test_nothing_is_chosen_on_a_fresh_install(settings):
    assert settings.provider == ""
    assert settings.key("gemini") == settings.key("claude") == ""


def test_existing_setup_with_only_a_gemini_key_keeps_working(tmp_path):
    path = tmp_path / ".env"
    path.write_text("LLM_API_KEY=abcdefgh1234\nLLM_MODEL=gemini-custom\n# my note\n")
    settings = Settings(path)
    assert (settings.provider, settings.model("gemini")) == ("gemini", "gemini-custom")
    settings.save_key("claude", "sk-ant-abcdefgh")
    assert "# my note" in path.read_text() and settings.key("gemini") == "abcdefgh1234"


def test_example_file_does_not_count_as_a_key(tmp_path):
    path = tmp_path / ".env"
    path.write_text("LLM_API_KEY=your-key-here\n")
    assert Settings(path).provider == ""


def test_only_the_user_can_read_the_key_file(settings):
    settings.save_key("gemini", "abcdefgh1234")
    assert stat.S_IMODE(settings.path.stat().st_mode) == 0o600
    settings.path.chmod(0o644)
    Settings(settings.path)
    assert stat.S_IMODE(settings.path.stat().st_mode) == 0o600


def test_keys_can_be_replaced_and_removed(settings):
    settings.save_key("claude", " sk-ant-first-key ")
    settings.save_key("claude", "sk-ant-second$KEY#1")
    assert settings.key("claude") == "sk-ant-second$KEY#1"
    settings.remove_key("claude")
    settings.remove_key("claude")
    assert settings.key("claude") == ""


@pytest.mark.parametrize("key", ["", "short", "has a space in it", "line\nLLM_PROVIDER=claude",
                                 "quote'quote'quote", "é" * 20])
def test_broken_keys_are_refused(settings, key):
    with pytest.raises(ValueError):
        settings.save_key("gemini", key)


def test_claude_key_from_the_shell_is_not_used_silently(settings, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-the-shell")
    assert settings.key("claude") == ""


def test_choosing_a_model(settings):
    settings.choose("ollama", "qwen3:8b")
    assert (settings.provider, settings.model("ollama")) == ("ollama", "qwen3:8b")
    for provider, model in (("openai", "x"), ("ollama", "a b"), ("ollama", "x\ny"), ("ollama", "")):
        with pytest.raises(ValueError):
            settings.choose(provider, model)


def test_the_app_knows_who_receives_a_story(settings):
    assert settings.destination("ollama", "phi4-mini") == ""
    assert settings.destination("ollama", "gpt-oss:120b-cloud") == "Ollama's cloud"
    assert settings.destination("gemini", "x") == "Google"
    assert settings.destination("claude", "x") == "Anthropic"
    settings.path.write_text("OLLAMA_BASE_URL=http://gpu.example.com:11434\n")
    assert settings.destination("ollama", "phi4-mini") == "gpu.example.com"


def test_this_version_has_release_notes():
    from testgen import __version__

    changelog = Path(__file__).parent.parent / "CHANGELOG.md"
    assert f"## {__version__}" in changelog.read_text(encoding="utf-8").splitlines()
