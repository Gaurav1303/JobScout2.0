"""Board health: which career sites keep failing across runs.

A board that fails once is usually a blip; one that fails run after run has
probably moved or changed shape (a new token, a new API). Every run records
each board's outcome; this reads them back.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from .store.models import RunRow

#: Failing this many runs in a row earns a warning in the digest.
STREAK_WARNING = 3


@dataclass
class BoardHealth:
    company: str
    source: str
    runs: int = 0
    failures: int = 0
    #: Failures in a row, most recent run backwards.
    streak: int = 0
    last_error: str = ""
    _seen_ok: bool = field(default=False, repr=False)

    @property
    def provider(self) -> str:
        return self.source.split(":", 1)[0]

    @property
    def ok_rate(self) -> float:
        return 1 - self.failures / self.runs if self.runs else 1.0


def board_health(engine: Engine, *, search_id: str | None = None, last_runs: int = 10) -> list[BoardHealth]:
    """Each board's record over the most recent runs (newest first in the scan), worst first."""
    with Session(engine) as session:
        query = select(RunRow).where(RunRow.status != "running").order_by(col(RunRow.id).desc()).limit(last_runs)
        if search_id:
            query = query.where(RunRow.search_id == search_id)
        runs = list(session.exec(query))
    boards: dict[tuple[str, str], BoardHealth] = {}
    for run in runs:
        for entry in run.boards or []:
            key = (entry.get("company", ""), entry.get("source", ""))
            health = boards.setdefault(key, BoardHealth(*key))
            health.runs += 1
            if entry.get("error"):
                health.failures += 1
                health.last_error = health.last_error or str(entry["error"])
                if not health._seen_ok:
                    health.streak += 1
            else:
                health._seen_ok = True
    return sorted(boards.values(), key=lambda h: (-h.streak, -h.failures, h.company.lower()))


def failing_streaks(engine: Engine, search_id: str, failing_now: Iterable[tuple[str, str]]) -> dict[tuple[str, str], int]:
    """For boards failing in this run: how many runs in a row they've failed, counting this one."""
    past = {(h.company, h.source): h.streak for h in board_health(engine, search_id=search_id, last_runs=STREAK_WARNING * 3)}
    return {key: past.get(key, 0) + 1 for key in failing_now}


def by_provider(entries: Iterable[tuple[str, bool]]) -> list[tuple[str, int, int]]:
    """``(provider, ok, total)`` from ``(source, ok)`` pairs, least healthy first."""
    totals: dict[str, list[int]] = {}
    for source, ok in entries:
        counts = totals.setdefault(source.split(":", 1)[0], [0, 0])
        counts[0] += int(ok)
        counts[1] += 1
    return sorted(((p, ok, total) for p, (ok, total) in totals.items()), key=lambda t: (t[1] / t[2], t[0]))
