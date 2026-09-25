"""Fake chat models for tests: scripted replies, recorded prompts, optional native structured output."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import ConfigDict, PrivateAttr

Reply = str | AIMessage | Exception | Callable[[list[BaseMessage]], Any]


class ScriptedChatModel(BaseChatModel):
    """Replies from ``replies`` in order (or ``responder(messages)``), recording every prompt.

    No native structured output, like many local models: ``with_structured_output``
    raises NotImplementedError, so callers take the prompt-and-parse route.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    replies: list[Any] = []
    responder: Callable[[list[BaseMessage]], Any] | None = None
    _calls: list[list[BaseMessage]] = PrivateAttr(default_factory=list)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[list[BaseMessage]]:
        return self._calls

    def prompt_text(self, index: int = -1) -> str:
        return "\n".join(m.text for m in self._calls[index])

    def _next(self, messages: list[BaseMessage]) -> Any:
        with self._lock:
            self._calls.append(list(messages))
            if self.responder is not None:
                return self.responder(messages)
            if not self.replies:
                raise AssertionError("ScriptedChatModel ran out of replies")
            return self.replies.pop(0)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        reply = self._next(messages)
        if isinstance(reply, Exception):
            raise reply
        message = reply if isinstance(reply, AIMessage) else AIMessage(content=str(reply))
        return ChatResult(generations=[ChatGeneration(message=message)])


class NativeChatModel(ScriptedChatModel):
    """A model with native structured output: replies are schema instances, dicts, or exceptions."""

    def with_structured_output(self, schema, **kwargs):
        def run(messages):
            reply = self._next(list(messages) if isinstance(messages, list) else [messages])
            if isinstance(reply, Exception):
                raise reply
            if callable(reply):
                reply = reply(messages)
            return reply

        return RunnableLambda(run)
