"""Keep jobs posted inside the time window.

A job with no date is dropped unless ``include_undated`` is set - silently
keeping it would make the window meaningless. A date-only posting ("March
5, 2026") parses to midnight but may have landed any time that day, so it is
compared against the end of its day: this morning's run must not drop a job
that merely *parsed* as 32h old.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..boards.models import Job, Precision
from ..criteria import Criteria
from .base import Outcome, reject

DATE_ONLY_GRACE = timedelta(hours=24)


def within_window(jobs: list[Job], criteria: Criteria, *, now: datetime | None = None) -> Outcome:
    since = criteria.since
    if since is None:
        return list(jobs), []
    now = now or datetime.now(UTC)
    kept, rejected = [], []
    for job in jobs:
        if job.posted_at is None:
            if criteria.include_undated:
                kept.append(job)
            else:
                rejected.append(reject(job, "posted_within", "no parseable post date"))
            continue
        effective = job.posted_at + DATE_ONLY_GRACE if job.precision is Precision.DATE_ONLY else job.posted_at
        if effective >= since:
            kept.append(job)
        else:
            hours = (now - job.posted_at).total_seconds() / 3600
            rejected.append(reject(job, "posted_within", f"posted {hours:.1f}h ago, outside window"))
    return kept, rejected


def dedupe(jobs: list[Job]) -> list[Job]:
    """The same posting reached through two boards collapses to one, preferring a dated copy."""
    seen: dict[tuple[str, str], Job] = {}
    for job in jobs:
        key = job.dedupe_key
        existing = seen.get(key)
        if existing is None or (existing.posted_at is None and job.posted_at is not None):
            seen[key] = job
    return list(seen.values())
