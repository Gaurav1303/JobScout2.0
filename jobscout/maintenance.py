"""Housekeeping: forget old seen/first-seen entries, cached LLM answers and run checkpoints."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, select

from .context import AppContext
from .graph import sqlite_checkpointer
from .llm import LLMCache
from .service import AWAITING_APPROVAL
from .store.db import aware
from .store.models import RunRow
from .store.tracking import FirstSeenStore, SeenStore

logger = logging.getLogger(__name__)

#: Checkpoints (for resuming a run) are kept this long; the run log itself stays.
CHECKPOINT_RETENTION = timedelta(days=14)


def prune(app: AppContext, *, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    SeenStore(app.engine, "").prune(now=now)
    FirstSeenStore(app.engine).prune(now=now)
    cache_rows = LLMCache(app.engine).prune(now=now)
    threads = 0
    cutoff = now - CHECKPOINT_RETENTION
    with Session(app.engine) as session:
        old = [r for r in session.exec(select(RunRow).where(RunRow.thread_id != "")) if aware(r.started_at) < cutoff]
    if old and app.settings.checkpoint_path.exists():
        saver = sqlite_checkpointer(app.settings.checkpoint_path)
        try:
            for row in old:
                saver.delete_thread(row.thread_id)
                threads += 1
        finally:
            saver.conn.close()
        with Session(app.engine) as session:
            for row in old:
                row = session.get(RunRow, row.id)
                row.thread_id = ""
                if row.status == AWAITING_APPROVAL:
                    row.status = "expired"
                session.add(row)
            session.commit()
    result = {"llm_cache_rows": cache_rows, "checkpoint_threads": threads}
    logger.info("maintenance: %s", result)
    return result
