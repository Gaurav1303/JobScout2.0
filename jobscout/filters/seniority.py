"""Seniority from the title, on the generic ladder: intern < associate < mid < senior < lead < manager < director.

Only unambiguous words count: "Product Manager" and "Account Manager" name a
job, not a management level, so a bare "Manager" isn't read as one, and
"Staff" only means a level in "Staff Engineer"-style titles. A title with no
level words is unknown and kept.
"""

from __future__ import annotations

import re

from ..boards.models import Job
from ..criteria import Criteria
from .base import Outcome, reject

_LEVELS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("intern", re.compile(r"\b(?:intern|internship|co-?op|apprentice|trainee)\b", re.I)),
    ("director", re.compile(r"\b(?:director|head of|vp|vice president|chief|cto|cfo|coo)\b", re.I)),
    ("manager", re.compile(r"\b(?:engineering manager|people manager|manager of|managing|general manager|group manager)\b", re.I)),
    # "Staff Engineer" is a level; "Staff Nurse" and "Staff Accountant" aren't.
    ("lead", re.compile(r"\b(?:lead|principal|distinguished|fellow)\b"
                        r"|\bstaff\s+(?:[a-z]+\s+){0,2}(?:engineer|scientist|developer|designer|researcher)\b", re.I)),
    ("senior", re.compile(r"\b(?:senior|sr\.?)(?!\s*(?:staff|principal))\b", re.I)),
    ("associate", re.compile(r"\b(?:junior|jr\.?|entry[\s-]level|graduate|new grad|associate)\b|\b(?:i|1)\s*$", re.I)),
    ("mid", re.compile(r"\b(?:mid[\s-]level|intermediate|ii|iii|2|3)\b", re.I)),
)


def seniority_of(title: str) -> str | None:
    for level, pattern in _LEVELS:
        if pattern.search(title or ""):
            return level
    return None


def by_seniority(jobs: list[Job], criteria: Criteria) -> Outcome:
    if not criteria.seniority:
        return list(jobs), []
    wanted = ", ".join(criteria.seniority)
    kept, rejected = [], []
    for job in jobs:
        level = seniority_of(job.title)
        if level is None or level in criteria.seniority:
            kept.append(job)
        else:
            rejected.append(reject(job, "seniority", f"{level}-level title, not {wanted}"))
    return kept, rejected
