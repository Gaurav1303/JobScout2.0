"""Shared pieces of the deterministic filters.

Every filter is a function ``(jobs, criteria) -> (kept, rejected)``. It never
mutates its input, and every job it drops comes back as a ``Rejection`` named
after its stage, so the digest can say where each company's jobs dropped out.
"""

from __future__ import annotations

from ..boards.models import Job, Rejection

#: Funnel stages, in the order jobs pass through them. A job rejected at a
#: stage passed every stage before it.
STAGES: tuple[str, ...] = (
    "posted_within",
    "role",
    "location",
    "work_mode",
    "employment",
    "keywords",
    "seniority",
    "experience",
    "fit_score",
    "already_sent",
)

Outcome = tuple[list[Job], list[Rejection]]


def reject(job: Job, stage: str, reason: str) -> Rejection:
    assert stage in STAGES, stage
    return Rejection(job, stage, reason)
