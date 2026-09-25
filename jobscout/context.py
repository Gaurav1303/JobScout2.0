"""Settings + database + LLM, opened once per process (CLI command, UI session, scheduler)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.engine import Engine

from .llm import LLM, LLMCache
from .settings import AppSettings, load_settings
from .store import make_engine


@dataclass
class AppContext:
    settings: AppSettings
    engine: Engine
    config_path: Path | None = None
    _extra: dict = field(default_factory=dict, repr=False)

    def llm(self) -> LLM:
        """A fresh LLM service (its call budget is per run)."""
        return LLM(self.settings.llm, cache=LLMCache(self.engine))


def open_app(config: str | Path | None = None, *, settings: AppSettings | None = None) -> AppContext:
    settings = settings or load_settings(config)
    settings.home.mkdir(parents=True, exist_ok=True)
    return AppContext(settings=settings, engine=make_engine(settings.db_path), config_path=Path(config) if config else None)
