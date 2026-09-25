import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field

from jobscout.llm.structured import StructuredOutputError, invoke_structured
from tests.fakes import NativeChatModel, ScriptedChatModel


class Verdict(BaseModel):
    relevant: bool
    fit_score: int = Field(ge=0, le=100)


ASK = [HumanMessage("Is this job a fit?")]


def test_native_structured_output():
    model = NativeChatModel(replies=[Verdict(relevant=True, fit_score=80)])
    assert invoke_structured(model, Verdict, ASK) == Verdict(relevant=True, fit_score=80)


def test_native_dict_reply_is_validated():
    model = NativeChatModel(replies=[{"relevant": False, "fit_score": 10}])
    assert invoke_structured(model, Verdict, ASK).fit_score == 10


def test_model_without_native_support_gets_json_instructions():
    model = ScriptedChatModel(replies=['```json\n{"relevant": true, "fit_score": 71}\n```'])
    notes: list[str] = []
    result = invoke_structured(model, Verdict, ASK, on_native_unsupported=lambda: notes.append("prompt"))
    assert result.fit_score == 71
    assert notes == ["prompt"]
    assert "JSON" in model.prompt_text() and '"fit_score"' in model.prompt_text()


def test_think_blocks_and_chatter_around_the_json_are_ignored():
    reply = '<think>hmm, the role is close</think>Sure! Here it is: {"relevant": true, "fit_score": 64} Hope that helps.'
    model = ScriptedChatModel(replies=[reply])
    assert invoke_structured(model, Verdict, ASK, mode="prompt").fit_score == 64


def test_one_repair_round_fixes_a_bad_reply():
    model = ScriptedChatModel(replies=['{"relevant": "maybe", "fit_score": 500}', '{"relevant": true, "fit_score": 90}'])
    assert invoke_structured(model, Verdict, ASK, mode="prompt").fit_score == 90
    assert len(model.calls) == 2
    assert "couldn't be used" in model.prompt_text(1)


def test_gives_up_after_the_repair_round():
    model = ScriptedChatModel(replies=["no idea", "still no idea"])
    with pytest.raises(StructuredOutputError, match="after a repair round"):
        invoke_structured(model, Verdict, ASK, mode="prompt")


def test_native_parse_failure_falls_back_to_prompt_in_auto_mode():
    from langchain_core.exceptions import OutputParserException

    model = NativeChatModel(replies=[OutputParserException("bad tool call"), '{"relevant": false, "fit_score": 5}'])
    assert invoke_structured(model, Verdict, ASK).fit_score == 5


def test_native_mode_does_not_fall_back():
    model = ScriptedChatModel(replies=[])
    with pytest.raises(StructuredOutputError, match="native structured output failed"):
        invoke_structured(model, Verdict, ASK, mode="native")


def test_server_rejecting_tools_falls_back():
    class BadRequestError(Exception):
        status_code = 400

    model = NativeChatModel(replies=[BadRequestError("tools not supported"), '{"relevant": true, "fit_score": 55}'])
    assert invoke_structured(model, Verdict, ASK).fit_score == 55


def test_other_errors_propagate():
    class AuthenticationError(Exception):
        status_code = 401

    model = NativeChatModel(replies=[AuthenticationError("bad key")])
    with pytest.raises(AuthenticationError):
        invoke_structured(model, Verdict, ASK)


def test_transient_network_error_is_retried_once():
    model = ScriptedChatModel(replies=[httpx.ConnectError("refused"), AIMessage(content='{"relevant": true, "fit_score": 60}')])
    assert invoke_structured(model, Verdict, ASK, mode="prompt").fit_score == 60


def test_every_request_is_counted():
    counted: list[int] = []
    model = ScriptedChatModel(replies=["garbage", '{"relevant": true, "fit_score": 1}'])
    invoke_structured(model, Verdict, ASK, mode="prompt", on_call=lambda: counted.append(1))
    assert len(counted) == 2
