"""Build a LangChain chat model for any supported provider from ``ModelSettings``.

One call site - ``init_chat_model`` - covers OpenAI, Gemini, Anthropic, Ollama,
and any OpenAI-compatible server (LM Studio, vLLM, llama.cpp, ...).
"""

from __future__ import annotations

import os

from langchain_core.language_models import BaseChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter

from .config import INSTALL_EXTRA, ModelSettings


class LLMUnavailable(RuntimeError):
    """The model can't be used: package not installed, no API key, or disabled."""


#: Local OpenAI-compatible servers want some key but ignore its value.
_PLACEHOLDER_KEY = "not-needed"


def build_model(settings: ModelSettings) -> BaseChatModel:
    try:
        from langchain.chat_models import init_chat_model
    except ImportError as exc:  # pragma: no cover - langchain is a core dependency
        raise LLMUnavailable("the langchain package isn't installed") from exc

    provider = "openai" if settings.provider == "openai_compatible" else settings.provider
    kwargs: dict = {"temperature": settings.temperature}
    if settings.provider == "ollama":
        if settings.base_url:
            kwargs["base_url"] = settings.base_url
        if settings.max_tokens:
            kwargs["num_predict"] = settings.max_tokens
        kwargs["client_kwargs"] = {"timeout": settings.timeout}
    else:
        kwargs.update(api_key=_api_key(settings), timeout=settings.timeout, max_retries=2)
        if settings.base_url:
            kwargs["base_url"] = settings.base_url
        if settings.max_tokens:
            kwargs["max_tokens"] = settings.max_tokens
    if settings.requests_per_second > 0:
        kwargs["rate_limiter"] = InMemoryRateLimiter(
            requests_per_second=settings.requests_per_second,
            check_every_n_seconds=0.05,
            max_bucket_size=max(1, int(settings.requests_per_second)),
        )

    try:
        return init_chat_model(settings.model, model_provider=provider, **kwargs)
    except ImportError as exc:
        extra = INSTALL_EXTRA[settings.provider]
        raise LLMUnavailable(
            f"{settings.provider} support isn't installed - run `uv sync --extra {extra}` "
            f"(or `pip install 'jobscout[{extra}]'`)"
        ) from exc


def _api_key(settings: ModelSettings) -> str:
    env = settings.key_env
    key = os.environ.get(env, "").strip() if env else ""
    if key:
        return key
    if settings.provider == "openai_compatible":
        return _PLACEHOLDER_KEY
    raise LLMUnavailable(f"{settings.provider}: no API key - set {env} in .env or the environment")
