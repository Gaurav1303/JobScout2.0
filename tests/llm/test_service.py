from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.messages import HumanMessage
from pydantic import BaseModel

from jobscout.llm import LLM, BudgetExceeded, LLMCache, LLMSettings, LLMUnavailable, check_connection
from jobscout.llm.config import ModelSettings
from jobscout.store import make_engine
from tests.fakes import NativeChatModel, ScriptedChatModel


class Answer(BaseModel):
    value: int


SETTINGS = LLMSettings(default={"provider": "openai", "model": "gpt-4.1-mini"}, budget={"max_calls_per_run": 3})


def llm_with(model, settings=SETTINGS, cache=None):
    built: list[ModelSettings] = []

    def factory(ms):
        built.append(ms)
        return model

    return LLM(settings, cache=cache, model_factory=factory), built


def ask(llm, n, version="v1"):
    return llm.structured("relevance_judge", Answer, [HumanMessage(f"q{n}")], prompt_version=version, cache_input=f"q{n}")


def test_cache_answers_repeat_questions_without_a_call():
    cache = LLMCache(make_engine(":memory:"))
    model = NativeChatModel(replies=[Answer(value=1), Answer(value=2)])
    llm, _ = llm_with(model, cache=cache)
    assert ask(llm, 1).value == 1
    assert ask(llm, 1).value == 1
    assert (llm.calls, llm.cache_hits) == (1, 1)

    # A new prompt version is a new question.
    assert ask(llm, 1, version="v2").value == 2


def test_cache_survives_a_new_run():
    engine = make_engine(":memory:")
    llm, _ = llm_with(NativeChatModel(replies=[Answer(value=7)]), cache=LLMCache(engine))
    ask(llm, 1)
    fresh, _ = llm_with(NativeChatModel(replies=[]), cache=LLMCache(engine))
    assert ask(fresh, 1).value == 7 and fresh.calls == 0


def test_cache_can_be_turned_off():
    settings = SETTINGS.model_copy(update={"cache": False})
    llm, _ = llm_with(NativeChatModel(replies=[Answer(value=1), Answer(value=1)]), settings, cache=LLMCache(make_engine(":memory:")))
    ask(llm, 1)
    ask(llm, 1)
    assert llm.calls == 2


def test_budget_stops_calls():
    llm, _ = llm_with(NativeChatModel(replies=[Answer(value=i) for i in range(5)]))
    for n in range(3):
        ask(llm, n)
    with pytest.raises(BudgetExceeded):
        ask(llm, 3)
    assert llm.budget_left() == 0


def test_model_is_built_once_per_settings():
    llm, built = llm_with(NativeChatModel(replies=[Answer(value=1), Answer(value=2)]))
    ask(llm, 1)
    ask(llm, 2)
    assert len(built) == 1


def test_prompt_fallback_is_remembered_per_model():
    model = ScriptedChatModel(replies=['{"value": 1}', '{"value": 2}'])
    llm, _ = llm_with(model)
    ask(llm, 1)
    ask(llm, 2)
    assert llm.calls == 2  # no second attempt at native output


def test_unconfigured_role_is_unavailable():
    llm = LLM(LLMSettings())
    assert not llm.configured("relevance_judge")
    with pytest.raises(LLMUnavailable, match="keyword-only"):
        ask(llm, 1)


def test_cache_prune_drops_old_entries():
    cache = LLMCache(make_engine(":memory:"))
    cache.put("old", "t", {"value": 1})
    cache.put("new", "t", {"value": 2})
    assert cache.prune(now=datetime.now(UTC) + timedelta(days=61)) == 2
    assert cache.get("old") is None


def test_check_connection_reports_success_and_failure():
    ok, detail = check_connection(ModelSettings(provider="ollama", model="llama3.1"),
                                  model_factory=lambda ms: ScriptedChatModel(replies=["OK"]))
    assert ok and "ollama:llama3.1 answered 'OK'" in detail

    def unavailable(ms):
        raise LLMUnavailable("openai: no API key - set OPENAI_API_KEY")

    ok, detail = check_connection(ModelSettings(provider="openai", model="gpt-4.1-mini"), model_factory=unavailable)
    assert not ok and "OPENAI_API_KEY" in detail
