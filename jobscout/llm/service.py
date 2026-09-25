"""The one object the pipeline uses to talk to language models, created per run.

It resolves each task's model from settings, answers from the cache when it
can, counts calls against the run's budget, and remembers when a model
needed the prompt fallback for structured output.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel

from .cache import LLMCache, cache_key
from .config import LLMSettings, ModelSettings
from .factory import LLMUnavailable, build_model
from .structured import invoke_structured

T = TypeVar("T", bound=BaseModel)
ModelFactory = Callable[[ModelSettings], BaseChatModel]


class BudgetExceeded(RuntimeError):
    """This run already made ``llm.budget.max_calls_per_run`` model calls."""


class LLM:
    def __init__(
        self,
        settings: LLMSettings,
        *,
        cache: LLMCache | None = None,
        model_factory: ModelFactory = build_model,
    ) -> None:
        self.settings = settings
        self.cache = cache if settings.cache else None
        self._factory = model_factory
        self._models: dict[str, BaseChatModel] = {}
        self._prompt_only: set[str] = set()
        self._lock = threading.Lock()
        self.calls = 0
        self.cache_hits = 0

    def configured(self, role: str) -> bool:
        """Whether ``role`` has a model in settings (it may still fail to build)."""
        return self.settings.for_role(role) is not None

    def model_settings(self, role: str) -> ModelSettings:
        settings = self.settings.for_role(role)
        if settings is None:
            raise LLMUnavailable(f"no model configured for {role} (keyword-only mode)")
        return settings

    def model(self, role: str) -> BaseChatModel:
        settings = self.model_settings(role)
        key = settings.model_dump_json()
        with self._lock:
            if key not in self._models:
                self._models[key] = self._factory(settings)
            return self._models[key]

    def structured(
        self,
        role: str,
        schema: type[T],
        messages: list[BaseMessage],
        *,
        prompt_version: str,
        cache_input: str | None,
    ) -> T:
        """``schema`` from ``role``'s model, via the cache when this exact question was asked before.

        ``cache_input`` None skips the call-level cache - for batched tasks that
        cache each item's answer instead (see ``item_cached`` / ``item_store``).
        """
        settings = self.model_settings(role)
        key = cache_key(f"{role}:{schema.__name__}", settings, prompt_version, cache_input) if cache_input is not None else None
        if self.cache is not None and key is not None:
            hit = self.cache.get(key)
            if hit is not None:
                with self._lock:
                    self.cache_hits += 1
                return schema.model_validate(hit)

        model_id = settings.model_dump_json()
        mode = "prompt" if model_id in self._prompt_only else settings.structured_output
        result = invoke_structured(
            self.model(role),
            schema,
            messages,
            mode=mode,
            on_call=self._count_call,
            on_native_unsupported=lambda: self._prompt_only.add(model_id),
        )
        if self.cache is not None and key is not None:
            self.cache.put(key, role, result.model_dump(mode="json"))
        return result

    def item_cached(self, role: str, task: str, prompt_version: str, item_input: str) -> dict | None:
        """One item's cached answer (a single job's verdict), or None."""
        if self.cache is None:
            return None
        hit = self.cache.get(cache_key(task, self.model_settings(role), prompt_version, item_input))
        if hit is not None:
            with self._lock:
                self.cache_hits += 1
        return hit

    def item_store(self, role: str, task: str, prompt_version: str, item_input: str, value: dict) -> None:
        if self.cache is not None:
            self.cache.put(cache_key(task, self.model_settings(role), prompt_version, item_input), task, value)

    def budget_left(self) -> int:
        return max(0, self.settings.budget.max_calls_per_run - self.calls)

    def _count_call(self) -> None:
        with self._lock:
            if self.calls >= self.settings.budget.max_calls_per_run:
                raise BudgetExceeded(f"reached the budget of {self.settings.budget.max_calls_per_run} LLM calls per run")
            self.calls += 1


def check_connection(settings: ModelSettings, *, model_factory: ModelFactory = build_model) -> tuple[bool, str]:
    """Send a tiny prompt; ``(ok, detail)``. Used by the UI's "Test connection" and ``jobscout llm check``."""
    started = time.monotonic()
    try:
        model = model_factory(settings.model_copy(update={"max_tokens": 16, "requests_per_second": 0}))
        reply = model.invoke([HumanMessage("Reply with the single word: OK")])
    except LLMUnavailable as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - report any provider error to the user
        return False, f"{type(exc).__name__}: {str(exc)[:300]}"
    elapsed = int((time.monotonic() - started) * 1000)
    text = (reply.text or "").strip().replace("\n", " ")
    return True, f"{settings.describe()} answered {text[:40]!r} in {elapsed}ms"
