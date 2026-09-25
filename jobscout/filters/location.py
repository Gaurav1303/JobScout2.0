"""Keep jobs in the places the user wants, and in the work modes they accept.

A job with several locations passes if any one of them is wanted. A job
whose location only says "Remote" / "Anywhere" names no place, so it passes
when the user accepts remote work. ``remote_anywhere`` also keeps remote jobs
based elsewhere ("Remote - US" for someone in India).
"""

from __future__ import annotations

import re

from ..boards.models import Job
from ..criteria import Criteria
from ..geo import is_anywhere, is_placeless, location_matches, resolve_place
from .base import Outcome, reject

_HYBRID = re.compile(r"\bhybrid\b", re.I)


def in_locations(jobs: list[Job], criteria: Criteria) -> Outcome:
    if not criteria.locations:
        return list(jobs), []
    places = [resolve_place(p) for p in criteria.locations]
    label = ", ".join(criteria.locations)
    kept, rejected = [], []
    for job in jobs:
        if not job.locations:
            rejected.append(reject(job, "location", "no location listed"))
        elif any(location_matches(loc, place) for loc in job.locations for place in places):
            kept.append(job)
        elif criteria.accepts_remote and any(is_placeless(loc) or is_anywhere(loc) for loc in job.locations):
            kept.append(job)
        elif criteria.remote_anywhere and work_mode(job) == "remote":
            kept.append(job)
        else:
            rejected.append(reject(job, "location", f"{job.location_text!r} is not in {label}"))
    return kept, rejected


def work_mode(job: Job) -> str | None:
    """"remote", "hybrid", "onsite", or None when the posting doesn't say."""
    text = " ".join((job.location_text, job.title, job.employment_type or ""))
    if _HYBRID.search(text):
        return "hybrid"
    if job.remote is True:
        return "remote"
    if job.remote is False:
        return "onsite"
    return None


def in_work_modes(jobs: list[Job], criteria: Criteria) -> Outcome:
    if not criteria.work_modes:
        return list(jobs), []
    kept, rejected = [], []
    wanted = ", ".join(criteria.work_modes)
    for job in jobs:
        mode = work_mode(job)
        if mode is None or mode in criteria.work_modes:
            kept.append(job)
        else:
            rejected.append(reject(job, "work_mode", f"{mode}, not {wanted}"))
    return kept, rejected
