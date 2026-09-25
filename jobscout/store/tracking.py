"""The seen and first-seen stores (FaangScout 1.0's JSON files, moved into SQLite).

- **Seen**: postings already emailed for a search, so nothing is sent twice.
- **First seen**: for boards that publish no dates, when a posting first
  appeared - that becomes its posting date. The first time a board is
  tracked, its whole backlog is recorded undated, so it isn't all reported
  as "new".
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from ..boards.models import Job, Precision
from ..boards.seen import job_key
from .db import aware
from .models import FirstSeen, FirstSeenBoard, SeenJob

#: Longer than the longest time window (60 days), so an old posting is never re-sent.
SEEN_RETENTION = timedelta(days=90)
FIRST_SEEN_RETENTION = timedelta(days=60)


class SeenStore:
    def __init__(self, engine: Engine, search_id: str) -> None:
        self.engine = engine
        self.search_id = search_id

    def sent_keys(self, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        with Session(self.engine) as session:
            rows = session.exec(
                select(SeenJob.job_key).where(SeenJob.search_id == self.search_id, col(SeenJob.job_key).in_(keys))
            )
            return set(rows)

    def filter_new(self, jobs: list[Job]) -> list[Job]:
        sent = self.sent_keys([job_key(j) for j in jobs])
        return [j for j in jobs if job_key(j) not in sent]

    def mark(self, jobs: list[Job], *, now: datetime | None = None) -> None:
        stamp = now or datetime.now(UTC)
        with Session(self.engine) as session:
            for job in jobs:
                key = job_key(job)
                if session.get(SeenJob, (self.search_id, key)) is None:
                    session.add(SeenJob(search_id=self.search_id, job_key=key, sent_at=stamp))
            session.commit()

    def prune(self, *, now: datetime | None = None) -> None:
        cutoff = (now or datetime.now(UTC)) - SEEN_RETENTION
        with Session(self.engine) as session:
            session.exec(delete(SeenJob).where(SeenJob.sent_at < cutoff))
            session.commit()


class FirstSeenStore:
    """Dates FIRST_SEEN jobs by when a run first saw them; ``persist=False`` for dry runs."""

    def __init__(self, engine: Engine, *, persist: bool = True) -> None:
        self.engine = engine
        self.persist = persist

    def date(self, jobs: list[Job], *, now: datetime | None = None) -> list[Job]:
        now = now or datetime.now(UTC)
        undated = [j for j in jobs if j.precision is Precision.FIRST_SEEN]
        if not undated:
            return list(jobs)
        dates: dict[tuple[str, str], datetime | None] = {}
        with Session(self.engine) as session:
            boards = {f"{j.company}|{j.source}" for j in undated}
            tracked = {b.board_key for b in session.exec(select(FirstSeenBoard).where(col(FirstSeenBoard.board_key).in_(boards)))}
            new_boards = boards - tracked
            for board in new_boards:
                session.add(FirstSeenBoard(board_key=board, tracked_since=now))
            for job in undated:
                board, key = f"{job.company}|{job.source}", job_key(job)
                row = session.get(FirstSeen, (board, key))
                if row is None:
                    row = FirstSeen(board_key=board, job_key=key, first_seen=None if board in new_boards else now, last_seen=now)
                else:
                    row.last_seen = now
                session.add(row)
                dates[(board, key)] = aware(row.first_seen)
            if self.persist:
                session.commit()
            else:
                session.rollback()
        return [
            replace(j, posted_at=dates[(f"{j.company}|{j.source}", job_key(j))]) if j.precision is Precision.FIRST_SEEN else j
            for j in jobs
        ]

    def prune(self, *, now: datetime | None = None) -> None:
        cutoff = (now or datetime.now(UTC)) - FIRST_SEEN_RETENTION
        with Session(self.engine) as session:
            session.exec(delete(FirstSeen).where(FirstSeen.last_seen < cutoff))
            session.commit()
