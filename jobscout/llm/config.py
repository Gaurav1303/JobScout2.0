"""LLM settings: which provider and model each task uses (the ``llm:`` block of config.yaml).

A ``default`` model serves every task unless ``roles`` overrides it for one.
With no default and no override - or ``enabled: false`` - a task has no model
and the pipeline runs keyword-only.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Provider = Literal["openai", "google_genai", "anthropic", "ollama", "openai_compatible"]
PROVIDERS: tuple[str, ...] = ("openai", "google_genai", "anthropic", "ollama", "openai_compatible")

#: The tasks that may call a model. Each can have its own override in ``roles``.
ROLES: tuple[str, ...] = ("resume_extractor", "role_expander", "relevance_judge", "experience_reader")

#: Where each provider's API key is read from when ``api_key_env`` isn't set.
DEFAULT_KEY_ENV: dict[str, str | None] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google_genai": "GOOGLE_API_KEY",
    "openai_compatible": "OPENAI_API_KEY",
    "ollama": None,
}
#: The pip extra that installs each provider's LangChain package.
INSTALL_EXTRA: dict[str, str] = {
    "openai": "openai",
    "openai_compatible": "openai",
    "anthropic": "anthropic",
    "google_genai": "gemini",
    "ollama": "ollama",
}


class ModelSettings(BaseModel):
    """One concrete model: provider, name, and how to reach it."""

    model_config = ConfigDict(extra="forbid")

    provider: Provider
    model: str
    temperature: float = 0.0
    #: e.g. http://localhost:11434 (Ollama) or an OpenAI-compatible server's /v1 URL.
    base_url: str | None = None
    #: Name of the environment variable holding the API key; the key itself lives in .env.
    api_key_env: str | None = None
    max_tokens: int | None = None
    timeout: float = 90.0
    #: Client-side rate limit; 0 disables it.
    requests_per_second: float = 2.0
    #: "native" = the provider's tool/JSON mode, "prompt" = JSON instructions in the
    #: prompt plus a parser, "auto" = native, falling back to prompt when unsupported.
    structured_output: Literal["auto", "native", "prompt"] = "auto"
    #: USD per million tokens, for the UI's cost estimate. Optional.
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None

    @property
    def key_env(self) -> str | None:
        return self.api_key_env or DEFAULT_KEY_ENV[self.provider]

    def describe(self) -> str:
        return f"{self.provider}:{self.model}"


class RoleOverride(BaseModel):
    """Fields that replace the default model's for one task. Unset fields inherit."""

    model_config = ConfigDict(extra="forbid")

    provider: Provider | None = None
    model: str | None = None
    temperature: float | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    max_tokens: int | None = None
    timeout: float | None = None
    requests_per_second: float | None = None
    structured_output: Literal["auto", "native", "prompt"] | None = None
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_calls_per_run: int = Field(200, ge=0)
    max_jobs_judged_per_run: int = Field(400, ge=0)


class LLMSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: False = keyword-only mode: no task calls a model.
    enabled: bool = True
    default: ModelSettings | None = None
    roles: dict[str, RoleOverride] = Field(default_factory=dict)
    budget: Budget = Field(default_factory=Budget)
    cache: bool = True

    @model_validator(mode="after")
    def _check_roles(self) -> LLMSettings:
        unknown = set(self.roles) - set(ROLES)
        if unknown:
            raise ValueError(f"unknown llm role(s) {sorted(unknown)}; known: {', '.join(ROLES)}")
        for role, override in self.roles.items():
            switches = override.provider is not None and (self.default is None or override.provider != self.default.provider)
            if switches and not override.model:
                raise ValueError(f"llm.roles.{role} changes the provider, so it needs a model too")
            if self.default is None and override.provider is None and override.model is not None:
                raise ValueError(f"llm.roles.{role} needs a provider (there's no default model)")
        return self

    def for_role(self, role: str) -> ModelSettings | None:
        """The model ``role`` uses, or None when it has none (keyword-only)."""
        if role not in ROLES:
            raise KeyError(f"unknown llm role {role!r}")
        if not self.enabled:
            return None
        override = self.roles.get(role)
        base = self.default.model_dump() if self.default else {}
        if override is not None:
            changes = override.model_dump(exclude_none=True)
            if base and changes.get("provider") not in (None, base["provider"]):
                # Another provider's endpoint and key don't carry over.
                base.pop("base_url", None)
                base.pop("api_key_env", None)
            base.update(changes)
        if not base.get("provider") or not base.get("model"):
            return None
        return ModelSettings(**base)
