"""Employment type: full-time, part-time, contract, internship, temporary.

Boards write it every which way ("FullTime", "Full-time", "Regular",
"Permanent", "Fixed Term") or not at all; the title sometimes says
("... Intern", "Contract ..."). A job whose type can't be told is kept.
"""

from __future__ import annotations

import re

from ..boards.models import Job
from ..criteria import Criteria
from .base import Outcome, reject

_TYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("internship", re.compile(r"\b(?:intern|internship|co-?op|apprentice(?:ship)?|trainee)\b", re.I)),
    ("part_time", re.compile(r"\bpart[\s_-]?time\b", re.I)),
    ("temporary", re.compile(r"\b(?:temporary|temp|seasonal|fixed[\s_-]?term)\b", re.I)),
    ("contract", re.compile(r"\b(?:contract|contractor|freelance|consultant \(contract\))\b", re.I)),
    ("full_time", re.compile(r"\b(?:full[\s_-]?time|fulltime|regular|permanent)\b", re.I)),
)
_LABELS = {"full_time": "full-time", "part_time": "part-time", "contract": "contract",
           "internship": "internship", "temporary": "temporary"}


def employment_type(job: Job) -> str | None:
    for kind, pattern in _TYPES:
        if job.employment_type and pattern.search(job.employment_type):
            return kind
    for kind in ("internship", "contract", "part_time", "temporary"):
        pattern = dict(_TYPES)[kind]
        if pattern.search(job.title):
            return kind
    return None


def by_employment(jobs: list[Job], criteria: Criteria) -> Outcome:
    if not criteria.employment_types:
        return list(jobs), []
    wanted = ", ".join(_LABELS[t] for t in criteria.employment_types)
    kept, rejected = [], []
    for job in jobs:
        kind = employment_type(job)
        if kind is None or kind in criteria.employment_types:
            kept.append(job)
        else:
            rejected.append(reject(job, "employment", f"{_LABELS[kind]}, not {wanted}"))
    return kept, rejected
