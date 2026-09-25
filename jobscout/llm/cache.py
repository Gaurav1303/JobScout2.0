"""Remember LLM answers: a job judged against this profile yesterday isn't judged again today.

Keyed by (task, provider, model, prompt_version, input). Bumping a task's
prompt version invalidates its old answers.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session

from ..store.models import LlmCacheRow
from .config import ModelSettings

RETENTION = timedelta(days=60)


def cache_key(task: str, settings: ModelSettings, prompt_version: str, input_text: str) -> str:
    input_hash = hashlib.sha256(input_text.encode()).hexdigest()
    parts = [task, settings.provider, settings.model, settings.base_url or "", prompt_version, input_hash]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class LLMCache:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get(self, key: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            row = session.get(LlmCacheRow, key)
            return dict(row.value_json) if row is not None else None

    def put(self, key: str, task: str, value: dict[str, Any]) -> None:
        with Session(self.engine) as session:
            session.merge(LlmCacheRow(key=key, task=task, value_json=value, created_at=datetime.now(UTC)))
            session.commit()

    def prune(self, *, now: datetime | None = None) -> int:
        cutoff = (now or datetime.now(UTC)) - RETENTION
        with Session(self.engine) as session:
            result = session.exec(delete(LlmCacheRow).where(LlmCacheRow.created_at < cutoff))
            session.commit()
            return result.rowcount or 0
