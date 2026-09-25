import pytest
from pydantic import ValidationError

from jobscout.llm.config import LLMSettings
from jobscout.settings import AppSettings, load_settings, save_settings

DEFAULT = {"provider": "openai", "model": "gpt-4.1-mini", "base_url": "http://proxy/v1", "api_key_env": "MY_OPENAI"}


def test_role_uses_default_when_not_overridden():
    settings = LLMSettings(default=DEFAULT)
    model = settings.for_role("relevance_judge")
    assert (model.provider, model.model, model.base_url, model.key_env) == ("openai", "gpt-4.1-mini", "http://proxy/v1", "MY_OPENAI")


def test_override_on_same_provider_inherits_the_rest():
    settings = LLMSettings(default=DEFAULT, roles={"relevance_judge": {"model": "gpt-4.1-nano", "temperature": 0.2}})
    model = settings.for_role("relevance_judge")
    assert (model.model, model.temperature, model.base_url) == ("gpt-4.1-nano", 0.2, "http://proxy/v1")


def test_switching_provider_drops_the_defaults_endpoint_and_key():
    settings = LLMSettings(default=DEFAULT, roles={"resume_extractor": {"provider": "anthropic", "model": "claude-sonnet-5"}})
    model = settings.for_role("resume_extractor")
    assert model.base_url is None
    assert model.key_env == "ANTHROPIC_API_KEY"


def test_switching_provider_needs_a_model():
    with pytest.raises(ValidationError, match="needs a model"):
        LLMSettings(default=DEFAULT, roles={"resume_extractor": {"provider": "anthropic"}})


def test_unknown_role_is_rejected():
    with pytest.raises(ValidationError, match="unknown llm role"):
        LLMSettings(default=DEFAULT, roles={"judge": {"model": "x"}})


def test_no_model_means_keyword_only():
    assert LLMSettings().for_role("relevance_judge") is None
    assert LLMSettings(default=DEFAULT, enabled=False).for_role("relevance_judge") is None


def test_role_can_have_a_model_with_no_default():
    settings = LLMSettings(roles={"relevance_judge": {"provider": "ollama", "model": "llama3.1"}})
    assert settings.for_role("relevance_judge").provider == "ollama"
    assert settings.for_role("resume_extractor") is None


def test_ollama_has_no_key():
    assert LLMSettings(default={"provider": "ollama", "model": "qwen3"}).for_role("relevance_judge").key_env is None


def test_settings_round_trip_through_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    path = tmp_path / "config.yaml"
    settings = AppSettings(llm=LLMSettings(default=DEFAULT, roles={"relevance_judge": {"model": "gpt-4.1-nano"}}),
                           smtp={"host": "smtp.example.com", "username": "me@example.com"})
    save_settings(settings, path)
    assert "data_dir" not in path.read_text()  # the default isn't pinned into the file
    loaded = load_settings(path)
    assert loaded.llm == settings.llm
    assert loaded.smtp.from_address == "me@example.com"
    assert loaded.db_path == tmp_path / "home" / "jobscout.db"


def test_missing_config_file_gives_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path))
    settings = load_settings(tmp_path / "nope.yaml")
    assert settings.llm.for_role("relevance_judge") is None
    assert not settings.smtp.configured


def test_example_config_is_valid():
    from pathlib import Path

    import yaml

    data = yaml.safe_load((Path(__file__).parents[2] / "config.example.yaml").read_text())
    settings = AppSettings.model_validate(data)
    assert settings.llm.for_role("resume_extractor").describe() == "anthropic:claude-sonnet-5"
    assert settings.llm.for_role("role_expander").describe() == "openai:gpt-4.1-mini"


def test_every_documented_example_config_is_valid():
    from pathlib import Path

    import yaml

    examples = sorted((Path(__file__).parents[2] / "docs" / "config-examples").glob("*.yaml"))
    assert len(examples) >= 6
    for path in examples:
        settings = AppSettings.model_validate(yaml.safe_load(path.read_text()))
        judge = settings.llm.for_role("relevance_judge")
        assert (judge is None) == (path.stem == "keyword-only"), path.name
