import pytest

from jobscout.llm import factory
from jobscout.llm.config import ModelSettings
from jobscout.llm.factory import LLMUnavailable, build_model


def test_openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    model = build_model(ModelSettings(provider="openai", model="gpt-4.1-mini", max_tokens=300, timeout=20))
    assert type(model).__name__ == "ChatOpenAI"
    assert (model.model_name, model.max_tokens, model.request_timeout, model.max_retries) == ("gpt-4.1-mini", 300, 20, 2)
    assert model.openai_api_key.get_secret_value() == "sk-test"
    assert model.rate_limiter is not None


def test_openai_compatible_server_needs_no_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    model = build_model(ModelSettings(provider="openai_compatible", model="qwen2.5-7b-instruct",
                                      base_url="http://localhost:1234/v1", requests_per_second=0))
    assert type(model).__name__ == "ChatOpenAI"
    assert model.openai_api_base == "http://localhost:1234/v1"
    assert model.rate_limiter is None


def test_anthropic_reads_the_named_key(monkeypatch):
    monkeypatch.setenv("WORK_ANTHROPIC", "sk-ant-test")
    model = build_model(ModelSettings(provider="anthropic", model="claude-sonnet-5", api_key_env="WORK_ANTHROPIC"))
    assert type(model).__name__ == "ChatAnthropic"
    assert model.anthropic_api_key.get_secret_value() == "sk-ant-test"


def test_gemini(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "g-test")
    model = build_model(ModelSettings(provider="google_genai", model="gemini-2.5-flash", max_tokens=100))
    assert type(model).__name__ == "ChatGoogleGenerativeAI"
    assert model.max_output_tokens == 100


def test_ollama_needs_no_key():
    model = build_model(ModelSettings(provider="ollama", model="llama3.1", base_url="http://gpu-box:11434", max_tokens=64))
    assert type(model).__name__ == "ChatOllama"
    assert (model.base_url, model.num_predict) == ("http://gpu-box:11434", 64)


def test_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMUnavailable, match="set ANTHROPIC_API_KEY"):
        build_model(ModelSettings(provider="anthropic", model="claude-sonnet-5"))


def test_missing_package_names_the_extra(monkeypatch):
    import langchain.chat_models

    def not_installed(*args, **kwargs):
        raise ImportError("No module named 'langchain_google_genai'")

    monkeypatch.setattr(langchain.chat_models, "init_chat_model", not_installed)
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    with pytest.raises(LLMUnavailable, match=r"uv sync --extra gemini"):
        factory.build_model(ModelSettings(provider="google_genai", model="gemini-2.5-flash"))
