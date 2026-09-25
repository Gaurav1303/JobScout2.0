"""Get a Pydantic object out of any chat model.

Native structured output (tool calling / JSON mode) when the model supports
it. Otherwise - small local models, OpenAI-compatible servers without tool
support - the JSON schema goes into the prompt, the reply is parsed, and a
reply that doesn't parse gets one repair round.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Literal, TypeVar

import httpx
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

#: Network hiccups worth one more try. Provider SDKs already retry HTTP 429/5xx.
TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (httpx.TransportError, ConnectionError, TimeoutError)
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)


class StructuredOutputError(RuntimeError):
    """The model's reply couldn't be turned into the schema, even after a repair round."""


class NativeUnsupported(Exception):
    """Raised internally when native structured output isn't available for a model."""


def invoke_structured(
    model: BaseChatModel,
    schema: type[T],
    messages: list[BaseMessage],
    *,
    mode: Literal["auto", "native", "prompt"] = "auto",
    on_call: Callable[[], None] | None = None,
    on_native_unsupported: Callable[[], None] | None = None,
) -> T:
    """Ask ``model`` for a ``schema`` instance.

    ``on_call`` runs before every model request (budget accounting).
    ``on_native_unsupported`` runs when ``auto`` mode found that native output
    doesn't work for this model, so the caller can go straight to ``prompt``
    next time.
    """
    tick = on_call or (lambda: None)
    if mode != "prompt":
        try:
            return _native(model, schema, messages, tick)
        except NativeUnsupported as exc:
            if mode == "native":
                raise StructuredOutputError(f"native structured output failed: {exc}") from exc
            if on_native_unsupported:
                on_native_unsupported()
    return _prompted(model, schema, messages, tick)


def _native(model: BaseChatModel, schema: type[T], messages: list[BaseMessage], tick) -> T:
    try:
        runnable = model.with_structured_output(schema)
    except NotImplementedError as exc:
        raise NativeUnsupported("not implemented for this model") from exc
    tick()
    try:
        result = runnable.with_retry(retry_if_exception_type=TRANSIENT_ERRORS, stop_after_attempt=2).invoke(messages)
    except (OutputParserException, ValidationError) as exc:
        raise NativeUnsupported(f"unparseable reply ({exc})") from exc
    except Exception as exc:
        if _is_bad_request(exc):
            raise NativeUnsupported(f"the server rejected it ({exc})") from exc
        raise
    if isinstance(result, schema):
        return result
    if isinstance(result, dict):
        try:
            return schema.model_validate(result)
        except ValidationError as exc:
            raise NativeUnsupported(f"reply didn't match the schema ({exc})") from exc
    raise NativeUnsupported(f"no structured reply (got {type(result).__name__})")


def _prompted(model: BaseChatModel, schema: type[T], messages: list[BaseMessage], tick) -> T:
    parser = PydanticOutputParser(pydantic_object=schema)
    request = [*messages, HumanMessage(parser.get_format_instructions() + "\n\nReply with the JSON object only.")]
    retrying = model.with_retry(retry_if_exception_type=TRANSIENT_ERRORS, stop_after_attempt=2)
    tick()
    reply = retrying.invoke(request)
    try:
        return parse_reply(parser, reply)
    except OutputParserException as first:
        repair = [
            *request,
            reply,
            HumanMessage(f"That reply couldn't be used: {_short(first)}\n"
                         "Reply again with only the corrected JSON object, nothing else."),
        ]
        tick()
        second = retrying.invoke(repair)
        try:
            return parse_reply(parser, second)
        except OutputParserException as exc:
            raise StructuredOutputError(f"reply didn't match {schema.__name__} after a repair round: {_short(exc)}") from exc


def parse_reply(parser: PydanticOutputParser, reply: BaseMessage) -> BaseModel:
    """Parse a text reply, tolerating code fences, <think> blocks, and chatter around the JSON."""
    text = reply.text if isinstance(reply, BaseMessage) else str(reply)
    text = _THINK.sub("", text).strip()
    try:
        return parser.parse(text)
    except OutputParserException:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        return parser.parse(text[start : end + 1])


def _is_bad_request(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return status == 400 or "BadRequest" in type(exc).__name__


def _short(exc: Exception, limit: int = 300) -> str:
    text = str(exc).split("\nFor troubleshooting")[0]
    return text[:limit]
